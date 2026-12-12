"""ARM SWD target model (cocotb): an SWJ-DP (ADIv5, SWD protocol version 1) with one MEM-AP
in front of a small memory. It also resolves the SWDIO wire.

    t = SwdTarget(swclk=(dut.uo_out, 4), host_out=(dut.uio_out, 2), host_oe=(dut.uio_oe, 2),
                  swdio=(dut.uio_in, 2))
    t.start()
    ... t.mem[addr] ...   # words, for checks / preloading

SWDIO wire: the host pad drives when its output enable is 1, the target when it is driving,
else the pull-up holds it at 1. Both driving at once is recorded in `contention` (whatever
the values). The resolved level is written to `swdio` (the chip's uio_in bit).

Protocol (bits on SWCLK rising edges; the target changes SWDIO right after a rising edge):
- Starts in JTAG mode and ignores SWD until it sees a line reset (>= 50 rising edges with
  SWDIO high), the 16-bit select sequence 0xE79E (LSB first) and another line reset. A line
  reset (in SWD mode) at any time aborts a packet and releases SWDIO. After a line reset the
  first packet must be a DPIDR read (else: no answer, logged as a protocol error).
- Packet: start(1) APnDP RnW A2 A3 parity stop(0) park(1) sampled on 8 rising edges; a bad
  parity/stop/park gives no answer. Then: turnaround edge, ACK driven after it (3 edges),
  then for reads 32 data bits + parity driven, released one edge later and one more
  turnaround edge is ignored; for writes, released after the ACK, one turnaround edge, then
  32 data bits + parity sampled (bad parity: write dropped, WDATAERR set, logged).
- ACK: FAULT if a sticky error flag is set (except DPIDR / CTRL/STAT reads, ABORT writes);
  WAIT for the first `ap_wait` AP accesses (counted down); else OK.
- DP: DPIDR (`dpidr`), ABORT (STKCMPCLR, STKERRCLR, WDERRCLR, ORUNERRCLR), CTRL/STAT
  (CDBGPWRUPACK/CSYSPWRUPACK follow their REQ bits after `pwrup_reads` reads of CTRL/STAT;
  STICKYERR bit 5, WDATAERR bit 7), SELECT (APSEL, APBANKSEL), RDBUFF (last AP read result).
- MEM-AP 0: CSW (size 32 only; AddrInc single), TAR, DRW, IDR = `ap_idr`; reads posted
  (return the previous AP read result; RDBUFF holds the new one). A DRW access outside
  [mem_base, mem_base + mem_size) is a bus error: STICKYERR. Other APs read 0.
- `corrupt_parity`: the next N read packets go out with the parity bit inverted.
Logs: `packets` [(ap, rnw, addr, ack, data)] (ack 'OK'/'WAIT'/'FAULT'; data None unless OK),
`line_resets`, `selected` (SWD mode entered), `errors` (protocol errors seen).
"""
import cocotb
from cocotb.utils import get_sim_time

from .pins import pin, wait_change

ACK_OK, ACK_WAIT, ACK_FAULT = 0b001, 0b010, 0b100      # bit 0 is sent first
STICKYERR, WDATAERR, STICKYCMP, STICKYORUN = 1 << 5, 1 << 7, 1 << 4, 1 << 1


def parity(x):
    return bin(x).count("1") & 1


class SwdTarget:
    def __init__(self, swclk, host_out, host_oe, swdio, dpidr=0x2BA01477, ap_idr=0x24770011,
                 mem_base=0x2000_0000, mem_size=1024, pwrup_reads=2, ap_wait=0,
                 corrupt_parity=0):
        self.swclk, self.host_out, self.host_oe, self.swdio = (
            pin(swclk), pin(host_out), pin(host_oe), pin(swdio))
        self.dpidr, self.ap_idr = dpidr, ap_idr
        self.mem_base, self.mem_size = mem_base, mem_size
        self.mem = {}
        self.pwrup_reads, self.ap_wait, self.corrupt_parity = pwrup_reads, ap_wait, corrupt_parity
        # DP / AP state
        self.ctrl = 0              # CTRL/STAT REQ bits + sticky flags
        self.pwr_reads = 0
        self.select = 0
        self.rdbuff = 0
        self.csw = 0x0300_0002
        self.tar = 0
        # wire and protocol state
        self.drive = None          # None (released) or 0/1
        self.contention = []
        self.errors = []
        self.packets = []
        self.line_resets = 0
        self.selected = False
        self.mode = "JTAG"         # JTAG -> SEL (sequence seen) -> SWD
        self.need_dpidr = True
        self.ones = 0
        self.hist = 0
        self.state = "IDLE"
        self.bits = []
        self.queue = []            # drive actions for the next rising edges
        self.after = "IDLE"        # state once the queue is empty
        self._req = None
        self._task = None

    # ---- wire -----------------------------------------------------------------------------
    def level(self):
        oe, out = self.host_oe.read(), self.host_out.read()
        host = out if oe == 1 else None
        if oe is None:
            self.errors.append(f"{get_sim_time('ns')}: host SWDIO enable is x/z")
        if host is not None and self.drive is not None:
            self.contention.append((get_sim_time("ns"), host, self.drive))
        if host is not None:
            return host
        return 1 if self.drive is None else self.drive

    def _update(self):
        self.swdio.write(self.level())

    def _set_drive(self, v):
        self.drive = v
        self._update()

    def start(self):
        if self._task is None:
            self._task = cocotb.start_soon(self._run())
        return self

    def stop(self):
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def _run(self):
        self._update()
        last = self.swclk.read()
        while True:
            await wait_change(self.swclk, self.host_out, self.host_oe)
            self._update()
            v = self.swclk.read()
            if v != last and v == 1:
                self._rise(self.level())
            last = v

    # ---- protocol -------------------------------------------------------------------------
    def _line_reset(self):
        self.line_resets += 1
        if self.mode == "SEL":
            self.mode = "SWD"
            self.selected = True
        if self.mode == "SWD":
            if self.state == "WDATA" or self.queue:
                self.errors.append(f"line reset in state {self.state}")
            self.queue, self.state, self.bits = [], "IDLE", []
            self.need_dpidr = True
            if self.drive is not None:
                self._set_drive(None)

    def _rise(self, v):
        # line reset: >= 50 ones, ended by the first 0
        if v == 1:
            self.ones += 1
        else:
            if self.ones >= 50:
                self._line_reset()
            self.ones = 0
        if self.mode == "JTAG":
            self.hist = (self.hist >> 1) | (v << 15)
            if self.hist == 0xE79E:
                self.mode = "SEL"
            return
        if self.mode == "SEL":
            return
        if self.queue:                     # target-driven or skipped edges
            act = self.queue.pop(0)
            if act != "skip":
                self._set_drive(act)
            if not self.queue:
                self.state, self.bits = self.after, []
            return
        if self.state == "IDLE":
            if v == 1:
                self.state, self.bits = "REQ", [1]
            return
        self.bits.append(v)
        if self.state == "REQ" and len(self.bits) == 8:
            self._request(self.bits)
        elif self.state == "WDATA" and len(self.bits) == 33:
            self._write_data(self.bits)

    def _request(self, b):
        ap, rnw, a = b[1], b[2], (b[3] | b[4] << 1) << 2
        if b[5] != (b[1] ^ b[2] ^ b[3] ^ b[4]) or b[6] != 0 or b[7] != 1:
            if 0 in b:                    # all ones: part of a line reset, not an error
                self.errors.append(f"bad request {b}")
            self.state, self.bits = "IDLE", []
            return
        if self.need_dpidr and not (ap == 0 and rnw == 1 and a == 0):
            self.errors.append(f"packet {(ap, rnw, a)} before a DPIDR read after line reset")
            self.state, self.bits = "IDLE", []
            return
        ack = self._ack(ap, rnw, a)
        acts = [(ack >> i) & 1 for i in range(3)]        # driven after edges 8, 9, 10
        if ack == ACK_OK and rnw:
            data = self._read(ap, a)
            p = parity(data) ^ (1 if self.corrupt_parity > 0 else 0)
            if self.corrupt_parity > 0:
                self.corrupt_parity -= 1
            acts += [(data >> i) & 1 for i in range(32)] + [p, None, "skip"]
            self.after = "IDLE"
            self.packets.append((ap, rnw, a, "OK", data))
            if ap == 0 and a == 0:
                self.need_dpidr = False
        elif ack == ACK_OK:
            acts += [None, "skip"]                       # release, turnaround
            self.after = "WDATA"
            self._req = (ap, a)
        else:
            acts += [None, "skip"]
            self.after = "IDLE"
            self.packets.append((ap, rnw, a, "WAIT" if ack == ACK_WAIT else "FAULT", None))
        self.queue = acts
        self.state, self.bits = "ACK", []

    def _write_data(self, b):
        data = sum(bit << i for i, bit in enumerate(b[:32]))
        ap, a = self._req
        self.state, self.bits = "IDLE", []
        if b[32] != parity(data):
            self.ctrl |= WDATAERR
            self.errors.append(f"write parity error {data:#x}")
            self.packets.append((ap, 0, a, "OK", None))
            return
        self.packets.append((ap, 0, a, "OK", data))
        self._write(ap, a, data)

    def _ack(self, ap, rnw, a):
        if self.ctrl & (STICKYERR | WDATAERR | STICKYORUN | STICKYCMP):
            if not (ap == 0 and ((rnw and a in (0, 4)) or (not rnw and a == 0))):
                return ACK_FAULT
        if ap and self.ap_wait > 0:
            self.ap_wait -= 1
            return ACK_WAIT
        return ACK_OK

    # ---- registers ------------------------------------------------------------------------
    def _read(self, ap, a):
        if not ap:
            if a == 0x0:
                return self.dpidr
            if a == 0x4:
                self.pwr_reads += 1
                v = self.ctrl & ~(0xA << 28)
                if self.pwr_reads >= self.pwrup_reads:
                    v |= (self.ctrl & (5 << 28)) << 1     # ACK bits follow the REQ bits
                return v
            if a == 0x8:
                return self.rdbuff                         # RESEND
            return self.rdbuff                             # RDBUFF
        prev = self.rdbuff
        self.rdbuff = self._ap_read(((self.select >> 4) & 0xF) << 4 | a)
        return prev

    def _ap_read(self, reg):
        if (self.select >> 24) != 0:
            return 0
        if reg == 0x00:
            return self.csw | 0x40                          # DeviceEn
        if reg == 0x04:
            return self.tar
        if reg == 0x0C:
            v = self._mem(self.tar, None)
            return 0 if v is None else v
        if reg == 0xFC:
            return self.ap_idr
        return 0

    def _write(self, ap, a, v):
        if not ap:
            if a == 0x0:                                    # ABORT
                if v & 2: self.ctrl &= ~STICKYCMP
                if v & 4: self.ctrl &= ~STICKYERR
                if v & 8: self.ctrl &= ~WDATAERR
                if v & 16: self.ctrl &= ~STICKYORUN
            elif a == 0x4:
                self.ctrl = (self.ctrl & (STICKYERR | WDATAERR | STICKYORUN | STICKYCMP)) | (
                    v & 0x5000_0F01)
                self.pwr_reads = 0
            elif a == 0x8:
                self.select = v
            return
        if (self.select >> 24) != 0:
            return
        reg = ((self.select >> 4) & 0xF) << 4 | a
        if reg == 0x00:
            if v & 7 != 2:
                self.errors.append(f"CSW size {v & 7} not modelled")
            self.csw = v & 0xFFFF_FFBF
        elif reg == 0x04:
            self.tar = v
        elif reg == 0x0C:
            self._mem(self.tar, v)

    def _mem(self, addr, v):
        """Read (v None) or write the word at addr; a bus error sets STICKYERR."""
        off = addr - self.mem_base
        if addr & 3 or not 0 <= off < self.mem_size:
            self.ctrl |= STICKYERR
            return None
        if (self.csw >> 4) & 3 == 1:
            self.tar = (self.tar + 4) & 0xFFFF_FFFF
        if v is None:
            return self.mem.get(addr, 0)
        self.mem[addr] = v
        return v
