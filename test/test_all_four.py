"""Four protocols at once on the full chip (Plan 2, Task 8).

sw/examples/all_four.c is loaded over the SPI loader. Thread 0 runs a UART (banner + echo),
thread 1 a SPI NOR flash session, thread 2 an I2C EEPROM session, thread 3 a timed blink, all
at the same time on their own ports and pins (allocation and reasons in all_four.c):

    UART  port 0  TX uo_out[0], RX uio[2]          UartDevice
    SPI   port 1  SCK uo_out[1], MOSI uo_out[2],   SpiFlash (mode 0)
                  MISO uio[3]; CS# uo_out[3] GPIO
    I2C   port 2  SCL uio[1], port 3 SDA uio[0]    I2cBus (wired-AND) + I2cEeprom;
                  open-drain                        uio_in[7] = bench-only EEPROM pull-low wire
    blink GPIO_OE uio[4] (open-drain, LED on = 0)

Every pad and model pin is recorded on every change (time relative to the end of reset).
Checks per protocol, each independent:
- the C program's results in DMEM;
- the device model's own view (bytes received, flash/EEPROM memory, transactions);
- sigrok's decoders (uart, spi, i2c) on the recording; for I2C also the bus timing rules of
  test_i2c.py (exact SCL period/phase, START/STOP setup and hold);
- open-drain: no pad ever drives a 1 on SDA/SCL/blink;
- thread independence: each protocol is then run ALONE (run_mask = one thread) and its pins
  (driven by the chip and by the device) must change at exactly the same times, to the
  picosecond, as when all four run together.
Run: make -C test TB=tb TESTS=test_all_four WAVES=0 SIM_BUILD=sim_build/rtl_all_four
"""
import os
from collections import Counter

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, First, Timer
from cocotb.utils import get_sim_time

from system_util import CLK_NS, GL, HERE, Loader, SimBackend, regfile_arrays, wait_status
from system_util import zero_regs_gl
from models import pins
from models.i2c_eeprom import I2cBus, I2cEeprom
from models.uart import UartDevice
from sigrok_decode import PinRecorder, decode_i2c, decode_spi, decode_uart, sigrok_available
from test_i2c import check_timing, measure
from test_protocols import Program, RecordingFlash

VCD_DIR = os.path.join(HERE, "sim_build", "all_four_vcd")
ST_EBREAK = 2
UART, SPI, I2C, BLINK = 0, 1, 2, 3            # thread numbers = run_mask bits
NAMES = {UART: "uart", SPI: "spi", I2C: "i2c", BLINK: "blink"}

# program defaults (all_four.c)
UART_P = 64
BANNER = b"4 at once\r\n"
ECHO = bytes([0x55, 0x00, 0xFF, 0xA5, 0x3C, 0x81, 0x7E, 0x0F])
SPI_P = 8
FLASH_ADDR = 0x120
FLASH_DATA = b"Metronome SPI!\x00\x01"
EEPROM = 0x50
PAGE = [0xA5, 0x5A, 0x00, 0xFF, 0x12, 0x34, 0x80, 0x01]      # written at word address 0x10
BLINK_HALF, BLINK_N = 1000, 40
EE_WRITE_NS = 20_000
FLASH_PROGRAM_NS = CLK_NS * 1500

# pins: (signal, bit)
PINS = {
    UART: {"tx": ("uo_out", 0), "rx": ("uio_in", 2)},
    SPI: {"sck": ("uo_out", 1), "mosi": ("uo_out", 2), "cs": ("uo_out", 3),
          "miso": ("uio_in", 3)},
    I2C: {"scl": ("uio_in", 1), "sda": ("uio_in", 0), "scl_oe": ("uio_oe", 1),
          "sda_oe": ("uio_oe", 0), "scl_out": ("uio_out", 1), "sda_out": ("uio_out", 0)},
    BLINK: {"oe": ("uio_oe", 4), "out": ("uio_out", 4)},
}
SIGS = ("uo_out", "uio_out", "uio_oe", "uio_in")

assert sigrok_available(("uart", "spi", "i2c")), "sigrok-cli with uart/spi/i2c decoders needed"


class Recorder:
    """Every change of the chip's output pads and of uio_in, in ps since `t0_ps`."""

    def __init__(self, dut, t0_ps):
        self.dut, self.t0 = dut, t0_ps
        self.rows = []            # (ps, {sig: bits LSB first})
        self._task = None

    def _sample(self):
        t = int(get_sim_time("ps")) - self.t0
        row = {s: str(getattr(self.dut, s).value).lower()[::-1] for s in SIGS}
        if self.rows and self.rows[-1][0] == t:
            self.rows[-1] = (t, row)
        elif not self.rows or self.rows[-1][1] != row:
            self.rows.append((t, row))

    async def _run(self):
        d = self.dut
        trig = [getattr(d, s).value_change for s in SIGS]
        while True:
            self._sample()
            await First(*trig)
            await Timer(1, "ps")          # let every write of this time step land

    def start(self):
        self._task = cocotb.start_soon(self._run())
        return self

    def stop(self):
        self._sample()
        self._task.cancel()

    def trace(self, proto):
        """[(ps, (levels...))] of one protocol's pins, only where one of them changes."""
        pins = PINS[proto]
        out = []
        for t, row in self.rows:
            v = tuple(row[s][b] for s, b in pins.values())
            if not out or out[-1][1] != v:
                out.append((t, v))
        return out

    def vcd(self, proto, name):
        """A cycle-exact VCD of one protocol's pins for sigrok."""
        pins = list(PINS[proto])
        rec = PinRecorder(clock_period_ns=CLK_NS)
        tr = self.trace(proto)
        for t, v in tr:
            rec.record(t // (CLK_NS * 1000),
                       {n: (c if c in "01" else "x") for n, c in zip(pins, v)})
        os.makedirs(VCD_DIR, exist_ok=True)
        path = os.path.join(VCD_DIR, f"{name}.vcd")
        rec.write_vcd(path, end_cycle=tr[-1][0] // (CLK_NS * 1000) + 10)
        return path


_clock = None


async def setup(dut):
    """system_util.setup(), but the clock is started only once per cocotb test (one test may
    run the program twice: together, then alone)."""
    global _clock
    if _clock is None or _clock.done():
        _clock = cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    be = SimBackend(dut, div=4)
    dut.ena.value = 1
    pins._shadows.clear()          # models' bit-write shadows start from this 0, every run
    dut.uio_in.value = 0
    await be.idle()
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    if not GL:
        for arr in regfile_arrays(dut.user_project.u_top.u_core.u_rf):
            for i in range(64):
                arr[i].value = 0
    if GL:
        await zero_regs_gl(dut, Loader(be))
    await ClockCycles(dut.clk, 2)
    return Loader(be)


async def run(dut, mask):
    """Load all_four, enable the threads in `mask`, connect every model, run to the end.
    Returns (program, recorder, models, uart echo bytes received by the model)."""
    ld = await setup(dut)
    t0 = int(get_sim_time("ps"))
    prog = Program(ld, "all_four")
    await prog.load()
    await prog.set("run_mask", mask)

    uart = UartDevice(dut.clk, (dut.uo_out, 0), (dut.uio_in, 2), UART_P).start()
    flash = RecordingFlash((dut.uo_out, 1), (dut.uo_out, 3), (dut.uo_out, 2), (dut.uio_in, 3),
                           mode=0, program_ns=FLASH_PROGRAM_NS, miso_idle=1)
    bus = I2cBus(sda=(dut.uio_in, 0), scl=(dut.uio_in, 1))
    bus.add_sda(out=(dut.uio_out, 0), oe=(dut.uio_oe, 0), name="chip_sda")
    bus.add_scl(out=(dut.uio_out, 1), oe=(dut.uio_oe, 1), name="chip_scl")
    bus.add_sda(drive_low=(dut.uio_in, 7), name="eeprom_sda")
    ee = I2cEeprom((dut.uio_in, 1), (dut.uio_in, 0), (dut.uio_in, 7), addr=EEPROM,
                   write_ns=EE_WRITE_NS)
    bus.start()
    ee.start()
    rec = Recorder(dut, t0).start()

    async def flash_when_cs_high():
        # CS# is 0 from reset until the SPI thread parks it high
        while dut.uo_out.value.to_unsigned() >> 3 & 1 == 0:
            await ClockCycles(dut.clk, 1)
        flash.start()

    echo = {}

    async def uart_host():
        frame = 10 * UART_P
        echo["banner"] = await uart.recv(len(BANNER), timeout_ns=CLK_NS * frame * 40)
        await uart.send(ECHO)                      # back to back
        echo["echo"] = await uart.recv(len(ECHO), timeout_ns=CLK_NS * frame * 20)

    tasks = []
    if mask & 1 << SPI:
        tasks.append(cocotb.start_soon(flash_when_cs_high()))
    if mask & 1 << UART:
        tasks.append(cocotb.start_soon(uart_host()))
    await ld.run(1)
    await wait_status(ld, lambda s: all(v == ST_EBREAK for v in s), timeout_frames=100_000)
    for t in tasks:
        await t
    await ClockCycles(dut.clk, 200)
    rec.stop()
    for m in (uart, bus, ee):
        m.stop()
    if mask & 1 << SPI:
        flash.stop()
    return prog, rec, dict(uart=uart, flash=flash, bus=bus, ee=ee), echo


# ------------------------------------------------------------------------- per-protocol checks

async def check_uart(dut, prog, rec, m, echo):
    assert await prog.get("uart_done") == 1
    dut._log.info("uart: errors %d, echo_buf %s, model got %s", await prog.get("uart_errors"),
                  (await prog.get_bytes("echo_buf", len(ECHO))).hex(), echo)
    assert await prog.get("uart_errors") == 0
    assert await prog.get_bytes("echo_buf", len(ECHO)) == ECHO
    # model
    assert echo["banner"] == BANNER and echo["echo"] == ECHO
    assert not m["uart"].errors and m["uart"].glitches == 0
    # sigrok: chip TX = banner + echo, model TX (chip RX) = the echo data
    vcd = rec.vcd(UART, "uart_together")
    dec = decode_uart(vcd, tx="tx", rx="rx", bit_cycles=UART_P)
    assert bytes(b.value for b in dec["tx"]) == BANNER + ECHO
    assert bytes(b.value for b in dec["rx"]) == ECHO
    starts = [b.start for b in dec["tx"]]
    # the banner leaves back to back from the FIFO: frames exactly 10 bits apart
    assert {b - a for a, b in zip(starts, starts[1:len(BANNER)])} == {10 * UART_P}
    # each echo leaves after its byte has been received (stop bit sampled)
    for r, t in zip(dec["rx"], dec["tx"][len(BANNER):]):
        assert t.start > r.start + 9 * UART_P
    # back-to-back echo bytes: frames exactly 10 bits apart (full duplex at line rate)
    es = starts[len(BANNER):]
    assert {b - a for a, b in zip(es, es[1:])} == {10 * UART_P}, es


async def check_spi(dut, prog, rec, m):
    flash = m["flash"]
    assert await prog.get("spi_done") == 1
    assert await prog.get_bytes("jedec", 3) == bytes([0x4D, 0x40, 0x0C])
    assert await prog.get_bytes("flash_rb", 16) == FLASH_DATA
    polls = await prog.get("flash_polls")
    assert polls > 1
    # model
    assert flash.errors == [], flash.errors
    assert bytes(flash.mem[FLASH_ADDR:FLASH_ADDR + 16]) == FLASH_DATA
    cmds = [t[0][0] for t in flash.transactions]
    assert cmds == [0x9F, 0x06, 0x02] + [0x05] * polls + [0x03], [hex(c) for c in cmds]
    # sigrok: every frame's MOSI/MISO bytes as the model saw them
    vcd = rec.vcd(SPI, "spi_together")
    frames = [f for f in decode_spi(vcd, clk="sck", mosi="mosi", miso="miso", cs="cs", mode=0)
              if f]
    assert len(frames) == len(flash.transactions)
    for f, (mo, mi) in zip(frames, flash.transactions):
        assert bytes(w.mosi for w in f) == mo
        assert bytes(w.miso for w in f) == mi
    assert bytes(w.miso for w in frames[-1][4:]) == FLASH_DATA
    # the 16 read bytes leave back to back: word starts exactly 8 bit periods apart
    rd = frames[-1][4:]
    assert {b.start - a.start for a, b in zip(rd, rd[1:])} == {8 * SPI_P}


def i2c_expected(polls):
    ev = [("start", None), ("address-write", EEPROM), ("ack", None)]
    for b in [0x10] + PAGE:
        ev += [("data-write", b), ("ack", None)]
    ev.append(("stop", None))
    for _ in range(polls):
        ev += [("start", None), ("address-write", EEPROM), ("nack", None), ("stop", None)]
    ev += [("start", None), ("address-write", EEPROM), ("ack", None), ("stop", None)]
    ev += [("start", None), ("address-write", EEPROM), ("ack", None), ("data-write", 0x10),
           ("ack", None), ("repeat-start", None), ("address-read", EEPROM), ("ack", None)]
    for i, b in enumerate(PAGE):
        ev += [("data-read", b), ("ack" if i + 1 < len(PAGE) else "nack", None)]
    ev.append(("stop", None))
    return ev


async def check_i2c(dut, prog, rec, m):
    ee = m["ee"]
    assert await prog.get("i2c_done") == 1
    for k in ("ee_write", "ee_poll", "ee_read"):
        assert await prog.get(k) == 0, k
    polls = await prog.get("ee_polls")
    assert polls >= 1
    assert list(await prog.get_bytes("ee_rb", 8)) == PAGE
    # model
    assert ee.mem[0x10:0x18] == bytes(PAGE)
    assert all(b == 0xFF for i, b in enumerate(ee.mem) if not 0x10 <= i < 0x18)
    assert ee.writes == [{0x10 + i: v for i, v in enumerate(PAGE)}]
    assert ee.nacked_addr == polls
    # open-drain: the chip never drives a 1
    assert not m["bus"].violations, m["bus"].violations[:3]
    tr = rec.trace(I2C)
    names = list(PINS[I2C])
    col = {n: i for i, n in enumerate(names)}
    for t, v in tr:
        for line in ("scl", "sda"):
            assert not (v[col[line + "_oe"]] == "1" and v[col[line + "_out"]] != "0"), (t, v)
    # sigrok
    vcd = rec.vcd(I2C, "i2c_together")
    got = [(e.kind, e.value) for e in decode_i2c(vcd, scl="scl", sda="sda")]
    assert got == i2c_expected(polls)
    # bus timing, with test_i2c's rules (simulation speed preset = speed 2)
    edges = []
    for t, v in tr:
        row = (t // (CLK_NS * 1000), int(v[col["scl"]]), int(v[col["sda"]]),
               int(v[col["scl_oe"]] == "1"), int(v[col["sda_oe"]] == "1"))
        if not edges or edges[-1][1:] != row[1:]:
            if edges and edges[-1][0] == row[0]:
                edges[-1] = row
            else:
                edges.append(row)
    check_timing(measure(edges), 2, dut._log)


async def check_blink(dut, prog, rec, m):
    assert await prog.get("blink_done") == 1
    tr = rec.trace(BLINK)
    assert all(v[1] == "0" for _, v in tr), "blink pad value must stay 0 (open-drain)"
    toggles = [t for t, v in tr[1:]]
    assert len(toggles) == BLINK_N
    assert [v[0] for _, v in tr] == ["0"] + ["1", "0"] * (BLINK_N // 2)
    gaps = Counter(b - a for a, b in zip(toggles, toggles[1:]))
    assert gaps == Counter({BLINK_HALF * CLK_NS * 1000: BLINK_N - 1}), gaps


CHECKS = {UART: check_uart, SPI: check_spi, I2C: check_i2c, BLINK: check_blink}
_together = {}


async def together(dut):
    if "rec" not in _together:
        prog, rec, m, echo = await run(dut, 0xF)
        _together.update(prog=prog, rec=rec, m=m, echo=echo)
    return _together


@cocotb.test()
async def test_all_four_together(dut):
    """All four threads at once: every protocol checked by DMEM, model and sigrok."""
    r = await together(dut)
    await check_uart(dut, r["prog"], r["rec"], r["m"], r["echo"])
    await check_spi(dut, r["prog"], r["rec"], r["m"])
    await check_i2c(dut, r["prog"], r["rec"], r["m"])
    await check_blink(dut, r["prog"], r["rec"], r["m"])
    for p in (UART, SPI, I2C, BLINK):
        tr = r["rec"].trace(p)
        dut._log.info("%s: %d pin changes, last at cycle %d", NAMES[p], len(tr),
                      tr[-1][0] // (CLK_NS * 1000))


@cocotb.test()
@cocotb.parametrize(proto=[UART, SPI, I2C, BLINK])
async def test_all_four_alone_same_timing(dut, proto):
    """One protocol alone (the other threads stop at once): its pins must change at exactly
    the same times as with all four running, and it must still pass its own checks."""
    t = await together(dut)
    prog, rec, m, echo = await run(dut, 1 << proto)
    if proto == UART:
        await check_uart(dut, prog, rec, m, echo)
    else:
        await CHECKS[proto](dut, prog, rec, m)
    alone, both = rec.trace(proto), t["rec"].trace(proto)
    if alone != both:
        diff = next(i for i, (a, b) in enumerate(zip(alone + [None], both + [None])) if a != b)
        raise AssertionError(f"{NAMES[proto]}: alone and together differ at change {diff}: "
                             f"alone {alone[diff:diff + 3]} together {both[diff:diff + 3]} "
                             f"({len(alone)} vs {len(both)} changes)")
    dut._log.info("%s alone == together: %d pin changes identical to the picosecond",
                  NAMES[proto], len(alone))
