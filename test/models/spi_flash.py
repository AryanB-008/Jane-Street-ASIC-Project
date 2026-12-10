"""25-series style SPI NOR flash model (cocotb).

    flash = SpiFlash(dut.sck, dut.cs_n, dut.mosi, dut.miso, mode=0, size=4096)
    flash.start()
    ... flash.mem[addr] ...          # the memory array (bytearray), for checks / preloading

Pins may be whole 1-bit handles or (vector_handle, bit) pairs (see pins.py). The model has
no clock of its own: it reacts to SCK and CS# edges, so any SCK speed works.

Commands (MSB first, 24-bit addresses, address taken modulo ``size``):
  0x9F  JEDEC ID        -> ``jedec_id`` (default 0x4D 'M', 0x40, log2(size)), then 0xFF
  0x03  READ            addr, then data from addr, incrementing, wrapping at the end of memory
  0x06  WRITE ENABLE    sets WEL
  0x04  WRITE DISABLE   clears WEL
  0x05  READ STATUS     status byte repeated (bit 0 WIP, bit 1 WEL), live while WIP counts down
  0x02  PAGE PROGRAM    needs WEL; addr, data. Within the 256-byte page the address wraps; if
                        more than 256 bytes are sent, the last 256 count. Programming ANDs the
                        data into memory (NOR: bits only go 1 -> 0). Runs when CS# rises.
  0x20  SECTOR ERASE    needs WEL; addr; sets the 4 KB sector to 0xFF. Runs when CS# rises.
Write commands (0x06, 0x04, 0x02, 0x20) act only if CS# rises on a byte boundary (as on real
parts); otherwise they are dropped and recorded in ``errors``. Program/erase set WIP for
``program_ns`` / ``erase_ns`` of simulated time, then clear WIP and WEL. While WIP is set every
command except 0x05 is ignored. Unknown commands are ignored (MISO stays released).

SPI modes: CPOL = mode >> 1, CPHA = mode & 1. MOSI is sampled on the rising SCK edge in
modes 0 and 3 and on the falling edge in modes 1 and 2; MISO changes on the other edge. With CPHA = 0 the first output bit is driven when CS# falls. Output
changes happen in the same time step as the SCK edge (zero clock-to-out delay). When the
model has nothing to send (CS# high, command/address bytes, unknown commands) MISO is
``miso_idle`` (default 'z'; pass 0 or 1 for a fixed level). If SCK is not at the CPOL idle
level when CS# falls, the model records it in ``errors`` (a wrong-mode controller).
"""
import cocotb
from cocotb.triggers import Timer

from .pins import pin, wait_change

WIP, WEL = 0x01, 0x02


class SpiFlash:
    def __init__(self, sck, cs_n, mosi, miso, mode=0, size=4096, jedec_id=None,
                 program_ns=2000, erase_ns=5000, miso_idle="z"):
        assert mode in (0, 1, 2, 3)
        assert size >= 4096 and size & (size - 1) == 0
        self.sck, self.cs_n, self.mosi, self.miso = pin(sck), pin(cs_n), pin(mosi), pin(miso)
        self.mode, self.cpol, self.cpha = mode, mode >> 1, mode & 1
        self.size = size
        self.mem = bytearray(b"\xff" * size)
        self.jedec_id = bytes(jedec_id) if jedec_id else bytes(
            [0x4D, 0x40, size.bit_length() - 1])
        self.program_ns, self.erase_ns = program_ns, erase_ns
        self.miso_idle = miso_idle
        self.wel = False
        self.wip = False
        self.errors = []          # protocol problems seen (strings)
        self.log = []             # (command, address or None, number of data bytes)
        self._task = None
        self.miso.write(miso_idle)

    @property
    def status(self):
        return (WIP if self.wip else 0) | (WEL if self.wel else 0)

    def start(self):
        if self._task is None:
            self._task = cocotb.start_soon(self._run())
        return self

    def stop(self):
        if self._task is not None:
            self._task.cancel()
            self._task = None

    # ---- bit level ---------------------------------------------------------------------
    def _drive(self, k):
        """Drive output bit k (counting from the start of the transaction)."""
        byte = self._out.get(k // 8)
        self.miso.write(self.miso_idle if byte is None else (byte >> (7 - k % 8)) & 1)

    async def _run(self):
        while True:
            while self.cs_n.read() != 1:
                await wait_change(self.cs_n)
            while self.cs_n.read() != 0:
                await wait_change(self.cs_n)
            await self._transaction()

    async def _transaction(self):
        if self.sck.read() != self.cpol:
            self.errors.append(f"SCK={self.sck.read()} at CS# fall, mode {self.mode} "
                               f"expects {self.cpol}")
        self._rx = []             # bytes received
        self._out = {0: None}     # byte index -> output byte (None = release MISO)
        self._cmd_state = {}
        k = 0                     # bits sampled so far
        shift = 0
        sample_level = 1 if self.cpol == self.cpha else 0  # SCK level right after sample edge
        if self.cpha == 0:
            self._drive(0)
        last_sck = self.sck.read()
        while True:
            await wait_change(self.sck, self.cs_n)
            if self.cs_n.read() != 0:
                break
            s = self.sck.read()
            if s == last_sck or s is None:
                last_sck = s
                continue
            last_sck = s
            if s == sample_level:
                shift = (shift << 1) | (self.mosi.read() or 0)
                if self.mosi.read() is None:
                    self.errors.append(f"MOSI is {self.mosi.raw()} at sample {k}")
                k += 1
                if k % 8 == 0:
                    self._rx.append(shift & 0xFF)
                    shift = 0
                    self._out[k // 8] = self._byte_done(len(self._rx) - 1)
            else:
                self._drive(k)
        self.miso.write(self.miso_idle)
        self._finish(k)

    # ---- command level -----------------------------------------------------------------
    def _addr(self):
        r = self._rx
        return ((r[1] << 16) | (r[2] << 8) | r[3]) % self.size

    def _byte_done(self, i):
        """Byte i of the transaction has arrived; return the byte to send as byte i+1."""
        cmd = self._rx[0]
        st = self._cmd_state
        if self.wip and cmd != 0x05:
            return None
        if cmd == 0x9F:
            return self.jedec_id[i] if i < len(self.jedec_id) else 0xFF
        if cmd == 0x05:
            return self.status
        if cmd == 0x03 and i >= 3:
            a = (self._addr() + i - 3) % self.size
            return self.mem[a]
        if cmd == 0x02 and i >= 4:
            st.setdefault("data", []).append(self._rx[i])
        return None

    def _finish(self, nbits):
        if not self._rx:
            return
        cmd = self._rx[0]
        aligned = nbits % 8 == 0
        addr = self._addr() if len(self._rx) >= 4 else None
        self.log.append((cmd, addr, max(0, len(self._rx) - 4)))
        if self.wip and cmd != 0x05:
            return
        if cmd in (0x06, 0x04, 0x02, 0x20) and not aligned:
            self.errors.append(f"command 0x{cmd:02x} dropped: CS# rose after {nbits} bits")
            return
        if cmd == 0x06:
            self.wel = True
        elif cmd == 0x04:
            self.wel = False
        elif cmd == 0x02 and self.wel and addr is not None:
            sent = self._cmd_state.get("data", [])
            data = sent[-256:]
            if data:
                page = addr & ~0xFF
                start = (addr + len(sent) - len(data)) & 0xFF   # where the kept bytes begin
                for j, b in enumerate(data):
                    a = page | ((start + j) & 0xFF)
                    self.mem[a] &= b
                self._busy(self.program_ns)
            else:
                self.wel = False
        elif cmd == 0x20 and self.wel and addr is not None:
            base = addr & ~0xFFF
            self.mem[base:base + 4096] = b"\xff" * 4096
            self._busy(self.erase_ns)

    def _busy(self, ns):
        self.wip = True

        async def done():
            if ns > 0:
                await Timer(ns, "ns")
            self.wip = False
            self.wel = False
        cocotb.start_soon(done())
