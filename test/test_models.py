"""Self-tests for the far-end device models (test/models), on tb_models.v (no chip).

A small Python "controller" bit-bangs each protocol against each model, the way the chip's C
drivers will later. The controller code here is written independently of the models (e.g.
the UART checks decode a per-cycle trace of the line rather than reuse the model's receiver).
Groups can run as separate simulations: COCOTB_TEST_FILTER=test_uart / test_spi / test_i2c.
"""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge, Timer

from models.i2c_eeprom import I2cBus, I2cEeprom
from models.pins import Pin
from models.spi_flash import SpiFlash
from models.uart import UartDevice, parity_bit

CLK_NS = 10


async def start_clock(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    await ClockCycles(dut.clk, 2)


# ======================================================================================
# UART
# ======================================================================================
async def ctl_uart_send(clk, line, data, P, bits=8, parity=None, stop_bits=1, bad_stop=False):
    """Controller side: drive frames, every level change right after a rising edge."""
    await RisingEdge(clk)
    for v in data:
        seq = [0] + [(v >> i) & 1 for i in range(bits)]
        if parity:
            seq.append(parity_bit(v, bits, parity))
        seq += [0 if bad_stop else 1] * stop_bits
        for b in seq:
            line.write(b)
            await ClockCycles(clk, P)
    line.write(1)


async def record(clk, p, cycles):
    """Level of pin p just before each of the next `cycles` rising edges."""
    trace = []
    for _ in range(cycles):
        await RisingEdge(clk)
        trace.append(p.read())
    return trace


def decode_trace(trace, P, bits=8, parity=None, stop_bits=1):
    """Independent UART decoder over a per-cycle trace. Also checks that every level change
    inside a frame falls exactly on a bit boundary (multiple of P from the start edge)."""
    out, i, n = [], 0, len(trace)
    while i < n:
        if not (trace[i] == 0 and i > 0 and trace[i - 1] == 1):
            i += 1
            continue
        t0 = i
        nb = 1 + bits + (1 if parity else 0) + stop_bits
        if t0 + nb * P > n:
            break
        levels = []
        for k in range(nb):
            seg = trace[t0 + k * P: t0 + (k + 1) * P]
            assert len(set(seg)) == 1, f"bit {k} of frame at {t0} not constant: {seg}"
            levels.append(seg[0])
        assert levels[0] == 0
        v = sum(levels[1 + j] << j for j in range(bits))
        if parity:
            assert levels[1 + bits] == parity_bit(v, bits, parity), "bad parity from device"
        assert all(levels[-stop_bits:]), "bad stop bit from device"
        out.append(v)
        i = t0 + (nb - stop_bits) * P   # stop bit(s) start here; next start edge after it
    return out


@cocotb.test()
async def test_uart_device_receives(dut):
    """Controller -> device at several bit periods and frame formats; back-to-back bytes."""
    await start_clock(dut)
    rng = random.Random(1)
    c2d = Pin(dut.uart_c2d)
    for P, bits, parity, stop in [(2, 8, None, 1), (3, 8, None, 1), (16, 8, None, 1),
                                  (33, 8, "even", 1), (7, 7, "odd", 2), (5, 9, None, 2)]:
        dev = UartDevice(dut.clk, dut.uart_c2d, dut.uart_d2c, P, bits=bits, parity=parity,
                         stop_bits=stop).start()
        data = [rng.randrange(1 << bits) for _ in range(12)]
        await ctl_uart_send(dut.clk, c2d, data, P, bits, parity, stop)
        await ClockCycles(dut.clk, 2 * P)
        got = [f.data for f in dev.frames]
        assert got == data, f"P={P}: sent {data} got {got}"
        assert not dev.errors and dev.glitches == 0
        dev.stop()


@cocotb.test()
async def test_uart_baud_tolerance(dut):
    """Mid-bit sampling: a sender 4% fast or slow is still received correctly (this fails if
    the model samples anywhere but near the middle of each bit); 12% off is not."""
    await start_clock(dut)
    rng = random.Random(3)
    c2d = Pin(dut.uart_c2d)
    P = 50
    for Pc, ok in [(48, True), (52, True), (44, False), (56, False)]:
        dev = UartDevice(dut.clk, c2d, dut.uart_d2c, P).start()
        data = [rng.randrange(256) | 0x80 for _ in range(6)]   # MSB 1: a late stop shows
        await ctl_uart_send(dut.clk, c2d, data, Pc)
        await ClockCycles(dut.clk, 3 * P)
        good = [f.data for f in dev.frames] == data and not dev.errors
        assert good == ok, f"sender period {Pc} vs {P}: {dev.frames}"
        dev.stop()


@cocotb.test()
async def test_uart_framing_error(dut):
    await start_clock(dut)
    P = 8
    c2d = Pin(dut.uart_c2d)
    dev = UartDevice(dut.clk, c2d, dut.uart_d2c, P).start()
    await ctl_uart_send(dut.clk, c2d, [0x55], P)
    await ctl_uart_send(dut.clk, c2d, [0x00], P, bad_stop=True)   # line low through stop
    await ClockCycles(dut.clk, 3 * P)
    await ctl_uart_send(dut.clk, c2d, [0xA3], P)
    await ClockCycles(dut.clk, 2 * P)
    fr = dev.frames
    assert [f.data for f in fr] == [0x55, 0x00, 0xA3], fr
    assert [f.framing_error for f in fr] == [False, True, False], fr
    # parity error
    dev.stop()
    dev = UartDevice(dut.clk, c2d, dut.uart_d2c, P, parity="even").start()
    await ctl_uart_send(dut.clk, c2d, [0x01], P, parity="odd")  # wrong parity bit
    await ClockCycles(dut.clk, 2 * P)
    assert len(dev.frames) == 1 and dev.frames[0].parity_error


@cocotb.test()
async def test_uart_device_sends(dut):
    """Device -> controller: exact bit lengths and values from an independent trace decoder."""
    await start_clock(dut)
    rng = random.Random(2)
    d2c = Pin(dut.uart_d2c)
    for P, bits, parity, stop in [(2, 8, None, 1), (3, 8, None, 1), (13, 8, "odd", 2),
                                  (40, 8, None, 1)]:
        dev = UartDevice(dut.clk, dut.uart_c2d, dut.uart_d2c, P, bits=bits, parity=parity,
                         stop_bits=stop)
        data = [rng.randrange(1 << bits) for _ in range(8)]
        nb = 1 + bits + (1 if parity else 0) + stop
        rec = cocotb.start_soon(record(dut.clk, d2c, (len(data) * nb + 6) * P))
        await dev.send(data)
        trace = await rec
        assert decode_trace(trace, P, bits, parity, stop) == data, f"P={P}"


@cocotb.test()
async def test_uart_echo_on_vector_bits(dut):
    """Echo mode, with the model wired to single bits of vectors (as on the chip's pads), and
    a second model writing another bit of the same vector at the same time."""
    await start_clock(dut)
    P = 6
    ctl_tx = Pin((dut.pad_out, 0))
    ctl_tx.write(1)
    await ClockCycles(dut.clk, 2)
    echo = UartDevice(dut.clk, (dut.pad_out, 0), (dut.pad_in, 1), P, echo=True).start()
    other = UartDevice(dut.clk, dut.uart_c2d, (dut.pad_in, 2), P)
    data = [0x00, 0xFF, 0x5A, 0x81, 0x3C]
    rec1 = cocotb.start_soon(record(dut.clk, Pin((dut.pad_in, 1)), (len(data) * 10 + 16) * P))
    rec2 = cocotb.start_soon(record(dut.clk, Pin((dut.pad_in, 2)), (len(data) * 10 + 16) * P))
    cocotb.start_soon(other.send(bytes(reversed(data))))
    await ctl_uart_send(dut.clk, ctl_tx, data, P)
    assert decode_trace(await rec1, P) == data
    assert decode_trace(await rec2, P) == list(reversed(data))
    assert echo.received == bytes(data)
    assert await echo.recv(len(data), timeout_ns=100) == bytes(data)


# ======================================================================================
# SPI flash
# ======================================================================================
class SpiCtl:
    """Bit-banged SPI controller; `half` = half an SCK period in ns."""

    def __init__(self, dut, mode, half=20):
        self.d, self.cpol, self.cpha, self.half = dut, mode >> 1, mode & 1, half
        dut.spi_sck.value = self.cpol
        dut.spi_cs_n.value = 1
        dut.spi_mosi.value = 0

    def _miso(self):
        return Pin(self.d.spi_miso).read()          # None while released (z)

    async def xfer(self, tx, cs_end=True):
        """Send bytes, return the bytes read (None for a byte with any non-0/1 MISO bit)."""
        d, h = self.d, self.half
        d.spi_cs_n.value = 0
        await Timer(h, "ns")
        rx = []
        for byte in tx:
            v, bad = 0, False
            for i in range(7, -1, -1):
                bit = (byte >> i) & 1
                if self.cpha == 0:
                    d.spi_mosi.value = bit
                    await Timer(h, "ns")
                    m = self._miso()                  # sampled at the leading edge
                    d.spi_sck.value = 1 - self.cpol
                    await Timer(h, "ns")
                    d.spi_sck.value = self.cpol
                else:
                    d.spi_sck.value = 1 - self.cpol   # leading edge: both sides shift out
                    d.spi_mosi.value = bit
                    await Timer(h, "ns")
                    m = self._miso()                  # sampled at the trailing edge
                    d.spi_sck.value = self.cpol
                    await Timer(h, "ns")
                bad |= m is None
                v = (v << 1) | (m or 0)
            rx.append(None if bad else v)
        if self.cpha == 0:
            await Timer(h, "ns")
        if cs_end:
            d.spi_cs_n.value = 1
            await Timer(2 * h, "ns")
        return rx

    async def status(self):
        return (await self.xfer([0x05, 0]))[1]

    async def wait_idle(self, max_polls=1000):
        for n in range(max_polls):
            if not (await self.status()) & 1:
                return n
        raise TimeoutError("WIP never cleared")


@cocotb.test()
@cocotb.parametrize(mode=[0, 1, 2, 3])
async def test_spi_flash(dut, mode):
    await start_clock(dut)
    ctl = SpiCtl(dut, mode)
    await Timer(50, "ns")
    fl = SpiFlash(dut.spi_sck, dut.spi_cs_n, dut.spi_mosi, dut.spi_miso, mode=mode,
                  program_ns=3000, erase_ns=6000).start()
    ref = bytearray(b"\xff" * 4096)
    rng = random.Random(10 + mode)

    assert Pin(dut.spi_miso).raw() == "z", "MISO must be released while CS# high"
    r = await ctl.xfer([0x9F, 0, 0, 0, 0])
    assert r[0] is None, "MISO must be released during the command byte"
    assert r[1:] == [0x4D, 0x40, 0x0C, 0xFF], r
    assert await ctl.status() == 0

    # page program without WEL: ignored
    await ctl.xfer([0x02, 0, 0, 0x10, 0x00, 0x11])
    assert await ctl.status() == 0 and fl.mem == ref

    # WREN / WRDI
    await ctl.xfer([0x06])
    assert await ctl.status() == 0x02
    await ctl.xfer([0x04])
    assert await ctl.status() == 0x00
    # WREN cut short (CS# rises mid-byte) is dropped
    d = dut
    d.spi_cs_n.value = 0
    await Timer(20, "ns")
    # (no two of MOSI, SCK, CS# change in one time step: the order in which a simulator applies
    # same-step writes differs between Icarus and Verilator, and the model would see either)
    for bit in (0, 0, 0, 0, 0, 1, 1, 0, 1, 0, 1):   # 0x06 and 3 more bits
        d.spi_mosi.value = bit
        await Timer(20, "ns")
        d.spi_sck.value = 1 - (mode >> 1)
        await Timer(20, "ns")
        d.spi_sck.value = mode >> 1
        await Timer(20, "ns")
    d.spi_cs_n.value = 1
    await Timer(40, "ns")
    assert await ctl.status() == 0 and fl.errors and "dropped" in fl.errors[-1]
    fl.errors.clear()

    # page program 32 bytes from 0x1F0: wraps to 0x100 inside the page
    data = [rng.randrange(256) for _ in range(32)]
    await ctl.xfer([0x06])
    await ctl.xfer([0x02, 0x00, 0x01, 0xF0] + data)
    for j, b in enumerate(data):
        ref[0x100 | ((0xF0 + j) & 0xFF)] &= b
    assert (await ctl.status()) & 0x03 == 0x03, "WIP and WEL during program"
    r = await ctl.xfer([0x03, 0, 0x01, 0x00, 0])
    assert r[4] is None, "READ must be ignored while WIP"
    polls = await ctl.wait_idle()
    assert polls > 0
    assert await ctl.status() == 0, "WEL clears after program"
    r = await ctl.xfer([0x03, 0x00, 0x01, 0x00] + [0] * 256)
    assert r[4:] == list(ref[0x100:0x200])
    assert fl.mem == ref

    # NOR program only clears bits
    await ctl.xfer([0x06])
    await ctl.xfer([0x02, 0x00, 0x01, 0x00, 0x0F, 0xF0])
    ref[0x100] &= 0x0F
    ref[0x101] &= 0xF0
    await ctl.wait_idle()

    # 300 bytes into one page: the last 256 count
    big = [rng.randrange(256) for _ in range(300)]
    await ctl.xfer([0x06])
    await ctl.xfer([0x02, 0x00, 0x03, 0x00] + big)
    for j, b in enumerate(big[-256:]):
        ref[0x300 + ((300 - 256 + j) & 0xFF)] &= b
    await ctl.wait_idle()
    assert fl.mem == ref

    # read wraps at the end of memory
    fl.mem[0xFFE], fl.mem[0xFFF], fl.mem[0], fl.mem[1] = 1, 2, 3, 4
    ref[0xFFE], ref[0xFFF], ref[0], ref[1] = 1, 2, 3, 4
    r = await ctl.xfer([0x03, 0x00, 0x0F, 0xFE, 0, 0, 0, 0])
    assert r[4:] == [1, 2, 3, 4]

    # sector erase (address inside sector 0), needs WEL
    await ctl.xfer([0x20, 0x00, 0x01, 0x50])
    assert await ctl.status() == 0 and fl.mem == ref
    await ctl.xfer([0x06])
    await ctl.xfer([0x20, 0x00, 0x01, 0x50])
    assert (await ctl.status()) & 1
    await ctl.wait_idle()
    assert fl.mem == bytearray(b"\xff" * 4096)
    r = await ctl.xfer([0x03, 0, 0, 0] + [0] * 8)
    assert r[4:] == [0xFF] * 8

    assert not fl.errors, fl.errors
    assert Pin(dut.spi_miso).raw() == "z"


@cocotb.test()
async def test_spi_flash_wrong_mode_flagged(dut):
    """A controller idling SCK at the wrong level is recorded as a protocol error."""
    await start_clock(dut)
    ctl = SpiCtl(dut, 3)          # CPOL=1 controller
    await Timer(50, "ns")
    fl = SpiFlash(dut.spi_sck, dut.spi_cs_n, dut.spi_mosi, dut.spi_miso, mode=0,
                  miso_idle=1).start()
    await ctl.xfer([0x9F, 0])
    assert fl.errors and "CS# fall" in fl.errors[0]
    assert dut.spi_miso.value == 1, "fixed idle level"


# ======================================================================================
# I2C EEPROM
# ======================================================================================
class I2cCtl:
    """Bit-banged I2C controller using pull-low pins; t = quarter of an SCL period (ns)."""

    def __init__(self, dut, sda_pull_low, scl_pull_low, t=50):
        """sda_pull_low / scl_pull_low: functions taking 1 (pull the line low) or 0 (let go)."""
        self.d, self.t = dut, t
        self.sda_pull_low, self.scl_pull_low = sda_pull_low, scl_pull_low
        self.stretched_ns = 0

    async def _w(self, n=1):
        await Timer(n * self.t, "ns")

    def _sda(self, level):        # 1 = release
        self.sda_pull_low(0 if level else 1)

    async def _scl_high(self):
        self.scl_pull_low(0)
        while self.d.i2c_scl.value != 1:     # honour clock stretching
            await Timer(10, "ns")
            self.stretched_ns += 10

    def _scl_low(self):
        self.scl_pull_low(1)

    async def start(self):        # also a repeated start (from SCL low)
        self._sda(1)
        await self._w()
        await self._scl_high()
        await self._w()
        self._sda(0)
        await self._w()
        self._scl_low()
        await self._w()

    async def stop(self):
        self._sda(0)
        await self._w()
        await self._scl_high()
        await self._w()
        self._sda(1)
        await self._w(2)

    async def write_bit(self, b):
        self._sda(b)
        await self._w()
        await self._scl_high()
        await self._w(2)
        self._scl_low()
        await self._w()

    async def read_bit(self):
        self._sda(1)
        await self._w()
        await self._scl_high()
        await self._w()
        v = int(self.d.i2c_sda.value)
        await self._w()
        self._scl_low()
        await self._w()
        return v

    async def write_byte(self, b):
        for i in range(7, -1, -1):
            await self.write_bit((b >> i) & 1)
        return (await self.read_bit()) == 0        # True = ACK

    async def read_byte(self, ack):
        v = 0
        for _ in range(8):
            v = (v << 1) | await self.read_bit()
        await self.write_bit(0 if ack else 1)
        return v

    # transactions
    async def write(self, dev, word, data):
        await self.start()
        acks = [await self.write_byte(dev << 1)]
        if acks[0]:
            acks.append(await self.write_byte(word))
            for b in data:
                acks.append(await self.write_byte(b))
        await self.stop()
        return acks

    async def read(self, dev, n, word=None):
        """Random read (word given: write word, repeated START) or current-address read."""
        await self.start()
        if word is not None:
            if not await self.write_byte(dev << 1):
                await self.stop()
                return None
            assert await self.write_byte(word)
            await self.start()                       # repeated START
        if not await self.write_byte((dev << 1) | 1):
            await self.stop()
            return None
        out = [await self.read_byte(ack=i < n - 1) for i in range(n)]
        await self.stop()
        return out

    async def poll(self, dev, max_polls=200):
        for n in range(max_polls):
            await self.start()
            ok = await self.write_byte(dev << 1)
            await self.stop()
            if ok:
                return n
        raise TimeoutError("EEPROM never ACKed")


def i2c_setup(dut, **kw):
    for s in (dut.ctl_scl_low, dut.ctl_sda_low, dut.dev_sda_low, dut.dev_scl_low):
        s.value = 0
    bus = I2cBus(sda=dut.i2c_sda, scl=dut.i2c_scl)
    bus.add_sda(drive_low=dut.ctl_sda_low, name="ctl").add_sda(drive_low=dut.dev_sda_low)
    bus.add_scl(drive_low=dut.ctl_scl_low, name="ctl").add_scl(drive_low=dut.dev_scl_low)
    bus.start()
    ee = I2cEeprom(dut.i2c_scl, dut.i2c_sda, dut.dev_sda_low, **kw).start()
    return bus, ee, I2cCtl(dut, Pin(dut.ctl_sda_low).write, Pin(dut.ctl_scl_low).write)


@cocotb.test()
async def test_i2c_eeprom(dut):
    await start_clock(dut)
    bus, ee, ctl = i2c_setup(dut, write_ns=2000)
    await Timer(100, "ns")
    ref = bytearray(b"\xff" * 256)

    # byte write, then ACK polling while busy
    assert await ctl.write(0x50, 0x10, [0xA5]) == [True, True, True]
    ref[0x10] = 0xA5
    assert ee.busy
    polls = await ctl.poll(0x50)
    assert polls >= 1, "must NACK while the write cycle runs"
    assert await ctl.read(0x50, 1, word=0x10) == [0xA5]

    # page write with roll-over: 10 bytes from 0x3C land in page 0x38..0x3F
    data = list(range(0x60, 0x6A))
    assert all(await ctl.write(0x50, 0x3C, data))
    for j, b in enumerate(data):
        ref[0x38 + ((0x3C + j) & 7)] = b
    await ctl.poll(0x50)
    assert ee.mem == ref
    # sequential read of the page, then a current-address read continues after it
    assert await ctl.read(0x50, 8, word=0x38) == list(ref[0x38:0x40])
    assert await ctl.read(0x50, 2) == list(ref[0x40:0x42])

    # sequential read wraps at the end of memory
    ee.mem[0xFE], ee.mem[0xFF], ee.mem[0] = 0x11, 0x22, 0x33
    ref[0xFE], ref[0xFF], ref[0] = 0x11, 0x22, 0x33
    assert await ctl.read(0x50, 3, word=0xFE) == [0x11, 0x22, 0x33]

    # wrong address: NACK, and the following bytes are ignored
    nacked = ee.nacked_addr
    assert await ctl.write(0x51, 0x00, [0x99]) == [False]
    await ctl.start()
    assert not await ctl.write_byte(0x51 << 1)
    await ctl.write_byte(0x05)        # would be a word address; must be ignored
    await ctl.write_byte(0x77)
    await ctl.stop()
    assert ee.mem == ref and ee.nacked_addr == nacked + 2

    # a repeated START instead of STOP aborts a write
    await ctl.start()
    assert await ctl.write_byte(0x50 << 1)
    assert await ctl.write_byte(0x80)
    assert await ctl.write_byte(0x42)
    await ctl.start()
    assert await ctl.write_byte((0x50 << 1) | 1)
    assert await ctl.read_byte(ack=False) == ref[0x80]
    await ctl.stop()
    assert ee.mem == ref and not ee.busy

    assert not bus.violations and ee.starts == ee.stops + 4   # 4 repeated STARTs above


@cocotb.test()
async def test_i2c_clock_stretching(dut):
    await start_clock(dut)
    bus, ee, ctl = i2c_setup(dut, scl_drive=dut.dev_scl_low, stretch_ns=400, write_ns=0)
    await Timer(100, "ns")
    assert all(await ctl.write(0x50, 0x20, [1, 2, 3, 4]))
    assert await ctl.read(0x50, 4, word=0x20) == [1, 2, 3, 4]
    assert ctl.stretched_ns >= 400 * 5, ctl.stretched_ns


@cocotb.test()
async def test_i2c_pad_style_controller(dut):
    """The controller uses chip-style pads (out + output enable bits of vectors): it pulls
    low by enabling a 0. A pad that drives 1 is reported as an open-drain violation."""
    await start_clock(dut)
    for s in (dut.dev_sda_low, dut.dev_scl_low, dut.ctl_scl_low, dut.ctl_sda_low):
        s.value = 0
    sda_out, sda_oe = Pin((dut.pad_out, 4)), Pin((dut.pad_oe, 4))
    scl_out, scl_oe = Pin((dut.pad_out, 5)), Pin((dut.pad_oe, 5))
    for p in (sda_out, sda_oe, scl_out, scl_oe):
        p.write(0)
    await Timer(20, "ns")
    # resolved levels also go to chip-style input bits (like ui_in)
    bus = I2cBus(sda=[dut.i2c_sda, (dut.pad_in, 4)], scl=[dut.i2c_scl, (dut.pad_in, 5)])
    bus.add_sda(out=sda_out, oe=sda_oe, name="pad4").add_sda(drive_low=dut.dev_sda_low)
    bus.add_scl(out=scl_out, oe=scl_oe, name="pad5")
    bus.start()
    ee = I2cEeprom((dut.pad_in, 5), (dut.pad_in, 4), dut.dev_sda_low, write_ns=0).start()

    # pulling a line low = enabling the pad's 0 output
    ctl = I2cCtl(dut, sda_oe.write, scl_oe.write)
    await Timer(100, "ns")
    assert all(await ctl.write(0x50, 0x05, [0xC3, 0x3C]))
    assert await ctl.read(0x50, 2, word=0x05) == [0xC3, 0x3C]
    assert ee.mem[5:7] == b"\xc3\x3c" and not bus.violations
    # now break open-drain: enable a 1 on the SDA pad
    sda_out.write(1)
    sda_oe.write(1)
    await Timer(50, "ns")
    assert bus.violations and "not open-drain" in bus.violations[-1][1]
