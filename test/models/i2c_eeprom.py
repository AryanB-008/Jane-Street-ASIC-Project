"""24C02-style I2C EEPROM model and an open-drain bus resolver (cocotb).

Open drain: nobody drives a 1. Each party either pulls a line low or lets go; a pull-up makes
the line 1 when nobody pulls. ``I2cBus`` computes that wired-AND and writes it to the bus
nets that everyone reads (the bench's ``sda``/``scl`` wires, the chip's input pins):

    bus = I2cBus(sda=[dut.sda, (dut.ui_in, 2)], scl=dut.scl)
    bus.add_sda(drive_low=dut.dev_sda_low)                 # 1 = pull low (models)
    bus.add_sda(out=(dut.uio_out, 1), oe=(dut.uio_oe, 1))  # chip pad: pulls low when oe=1, out=0
    bus.start()
    eeprom = I2cEeprom(dut.scl, dut.sda, dut.dev_sda_low).start()

Slow rises (``rise_ns`` > 0): a real open-drain line falls fast (a transistor pulls it) but
rises through the pull-up R charging the bus C, reaching 70% of VDD (logic 1) only 1.2*RC
after the release. The bus models that as a delay: when everyone lets go, the line nets go to
1 only ``rise_ns`` later (and stay 0 if someone pulls again before that); falls are
immediate. Everyone (chip inputs, models, recorders) then sees the late rise.

A pad-style driver with oe=1 and out=1 drives a hard 1, which breaks open-drain rules: the bus
records it in ``violations`` (and still resolves the line as the wired-AND). An x/z enable
counts as released and is counted in ``unknown``.

EEPROM (24C02 behaviour, ``size`` <= 256 bytes, 8-byte pages, 8-bit word address):
- Byte / page write: S, addr+W, word, data..., P. Data bytes go into the page of the word
  address; the low 3 address bits roll over inside the page (a 9th byte overwrites the 1st).
  The write happens at STOP (a repeated START instead of STOP aborts it). After STOP the part
  is busy for ``write_ns`` and NACKs its address (acknowledge polling).
- Current-address read (S, addr+R, ...), random read (S, addr+W, word, Sr, addr+R, ...) and
  sequential read: bytes keep coming while the controller ACKs; a NACK ends the read. The
  address pointer wraps at the end of memory and points one past the last byte read/written.
- Other device addresses: no ACK, and the model ignores the bus until the next START.
- Bits are sampled on SCL rising edges. The model changes SDA in the same time step as the
  SCL falling edge (zero hold/output delay), and releases it after the ACK bit / each data bit.
- Clock stretching (off by default): with ``scl_drive`` given and ``stretch_ns`` > 0, the
  model holds SCL low for ``stretch_ns`` after the falling edge that ends each ACK bit.
"""
import cocotb
from cocotb.triggers import Timer
from cocotb.utils import get_sim_time

from .pins import pin, wait_change


def _pins(spec):
    if spec is None:
        return []
    if isinstance(spec, list):
        return [pin(s) for s in spec]
    return [pin(spec)]


class I2cBus:
    def __init__(self, sda, scl, rise_ns=0):
        self.lines = {"sda": _pins(sda), "scl": _pins(scl)}
        self.rise_ns = rise_ns
        self._want = {}           # wired-AND level now (before the rise delay)
        self._rising = {}         # line -> pending delayed-rise task
        self.drivers = {"sda": [], "scl": []}
        self.violations = []      # (sim time, text)
        self.unknown = 0
        self._last = {}
        self._task = None

    def _add(self, line, drive_low, out, oe, name):
        if drive_low is not None:
            self.drivers[line].append(("low", pin(drive_low), None, name or str(drive_low)))
        else:
            assert out is not None and oe is not None
            self.drivers[line].append(("pad", pin(out), pin(oe), name or str(out)))

    def add_sda(self, drive_low=None, out=None, oe=None, name=None):
        self._add("sda", drive_low, out, oe, name)
        return self

    def add_scl(self, drive_low=None, out=None, oe=None, name=None):
        self._add("scl", drive_low, out, oe, name)
        return self

    def level(self, line):
        """The wired-AND of everyone on `line` right now (1 = pulled up)."""
        low = False
        for kind, a, b, name in self.drivers[line]:
            if kind == "low":
                v = a.read()
                if v is None:
                    self.unknown += 1
                low |= v == 1
            else:
                en = b.read()
                if en is None:
                    self.unknown += 1
                elif en == 1:
                    o = a.read()
                    if o == 0:
                        low = True
                    else:
                        self.violations.append((get_sim_time("ns"),
                                                f"{name} drives {line} to {a.raw()} (not open-drain)"))
        return 0 if low else 1

    def _set(self, line, v):
        if self._last.get(line) != v:
            self._last[line] = v
            for p in self.lines[line]:
                p.write(v)

    async def _rise(self, line):
        await Timer(self.rise_ns, unit="ns")
        self._rising.pop(line, None)
        self._set(line, 1)

    def _update(self):
        for line in ("sda", "scl"):
            v = self.level(line)
            if self._want.get(line) == v:
                continue
            self._want[line] = v
            task = self._rising.pop(line, None)
            if task is not None:
                task.cancel()
            if v == 1 and self.rise_ns and self._last.get(line) == 0:
                self._rising[line] = cocotb.start_soon(self._rise(line))
            else:
                self._set(line, v)

    def start(self):
        if self._task is None:
            self._task = cocotb.start_soon(self._run())
        return self

    def stop(self):
        if self._task is not None:
            self._task.cancel()
            self._task = None
        for task in self._rising.values():
            task.cancel()
        self._rising.clear()

    async def _run(self):
        watch = [p for line in ("sda", "scl") for d in self.drivers[line]
                 for p in (d[1], d[2]) if p is not None]
        self._update()
        while True:
            await wait_change(*watch)
            self._update()


class I2cEeprom:
    def __init__(self, scl, sda_in, sda_drive, addr=0x50, size=256, page=8, write_ns=1000,
                 scl_drive=None, stretch_ns=0):
        assert 0 < size <= 256 and size & (size - 1) == 0
        self.scl, self.sda, self.sda_drive = pin(scl), pin(sda_in), pin(sda_drive)
        self.scl_drive = pin(scl_drive) if scl_drive is not None else None
        self.addr, self.size, self.page = addr, size, page
        self.write_ns, self.stretch_ns = write_ns, stretch_ns
        self.mem = bytearray(b"\xff" * size)
        self.ptr = 0              # internal address pointer
        self.busy = False         # internal write cycle in progress
        self.starts = self.stops = 0
        self.nacked_addr = 0      # address bytes this device did not ACK (busy or not ours)
        self.writes = []          # committed writes: list of {address: value}
        self._task = None
        self._state = "idle"
        self._role = None
        self._pending = None
        self.sda_drive.write(0)
        if self.scl_drive is not None:
            self.scl_drive.write(0)

    def start(self):
        if self._task is None:
            self._task = cocotb.start_soon(self._run())
        return self

    def stop(self):
        if self._task is not None:
            self._task.cancel()
            self._task = None

    # ---- bus events --------------------------------------------------------------------
    async def _run(self):
        ps, pd = self.scl.read(), self.sda.read()
        while True:
            await wait_change(self.scl, self.sda)
            s, d = self.scl.read(), self.sda.read()
            if s is not None and d is not None:
                if s != ps and ps is not None:
                    if s == 1:
                        self._rise(d)
                    else:
                        await self._fall()
                elif s == 1 and ps == 1 and pd is not None and d != pd:
                    self._start() if d == 0 else self._stop()
            ps, pd = self.scl.read(), self.sda.read()

    def _release(self):
        self.sda_drive.write(0)

    def _send_bit(self, b):
        self.sda_drive.write(0 if b else 1)

    def _start(self):
        self.starts += 1
        self._release()
        self._pending = None      # a repeated START aborts an unfinished write
        self._state, self._role, self._bit, self._shift = "rx", "addr", 0, 0

    def _stop(self):
        self.stops += 1
        self._release()
        if self._state != "idle" and self._role == "data" and self._pending:
            self._commit(self._pending)
        self._pending = None
        self._state = "idle"

    def _rise(self, sda):
        if self._state == "idle":
            return
        self._bit += 1
        if self._state == "rx" and self._bit <= 8:
            self._shift = ((self._shift << 1) | sda) & 0xFF
        elif self._state == "tx" and self._bit == 9:
            self._master_ack = sda == 0

    async def _fall(self):
        st = self._state
        if st == "rx":
            if self._bit == 8:
                self._acked = self._got_byte(self._shift)
                if self._acked:
                    self._send_bit(0)
            elif self._bit == 9:
                self._release()
                if not self._acked:
                    self._state = "idle"
                elif self._role == "read":
                    self._state = "tx"
                    self._load_and_send()
                else:
                    self._bit, self._shift = 0, 0
                if self._acked:
                    await self._stretch()
        elif st == "tx":
            if 1 <= self._bit <= 7:
                self._send_bit((self._tx >> (7 - self._bit)) & 1)
            elif self._bit == 8:
                self._release()
            elif self._bit == 9:
                if self._master_ack:
                    self._load_and_send()
                    await self._stretch()
                else:
                    self._release()
                    self._state = "idle"

    async def _stretch(self):
        if self.scl_drive is not None and self.stretch_ns > 0:
            self.scl_drive.write(1)
            await Timer(self.stretch_ns, "ns")
            self.scl_drive.write(0)

    def _load_and_send(self):
        self._tx = self.mem[self.ptr]
        self.ptr = (self.ptr + 1) % self.size
        self._bit = 0
        self._send_bit(self._tx >> 7)

    # ---- byte level --------------------------------------------------------------------
    def _got_byte(self, b):
        role = self._role
        if role == "addr":
            if b >> 1 != self.addr or self.busy:
                self.nacked_addr += 1
                return False
            self._role = "read" if b & 1 else "word"
            return True
        if role == "word":
            self.ptr = b % self.size
            self._role, self._pending = "data", {}
            return True
        if role == "data":
            self._pending[self.ptr] = b
            base = self.ptr - self.ptr % self.page
            self.ptr = base + (self.ptr + 1) % self.page
            return True
        return False

    def _commit(self, pending):
        for a, v in pending.items():
            self.mem[a] = v
        self.writes.append(dict(pending))
        if self.write_ns > 0:
            self.busy = True

            async def done():
                await Timer(self.write_ns, "ns")
                self.busy = False
            cocotb.start_soon(done())
