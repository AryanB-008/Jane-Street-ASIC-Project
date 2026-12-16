"""SPI target and I2C target in C on the full chip (Plan 3, Task 3: external clock).

sw/examples/spi_target.c: a 16-byte register file behind an SPI target (port 0 with
MT_CFG_EXTCLK): SCK = ui_in[3], MOSI = ui_in[4], CS# = ui_in[5], MISO = uo_out[0]. The bench is
the SPI controller (test/models/spi_controller.py plan, applied at exact cycles): random reads
and writes in all four modes, at the documented fastest clock (half period 6 cycles) and
slower. Checks, independent of each other:
  1. the controller's own view (MISO bytes it read at its sample edges) against a register-file
     model; 2. the program's DMEM (registers, every command byte, counts); 3. sigrok's SPI
     decoder on a cycle-exact recording of the pads (CS#-framed MOSI and MISO words).

sw/examples/i2c_target.c: an I2C target at 0x42 (port 0: EXTCLK on SCL = uio[1], FRAME for
START/STOP, open-drain SDA = uio[0], clock stretching on SCL). The bench is an I2C controller
with stretch support (test/models/i2c_controller.py), stepped every cycle, on a wired-AND bus
(models.i2c_eeprom.I2cBus) with the chip's pads. Checks: the controller's data and ACKs
against a model; the program's DMEM; sigrok's I2C decoder (start, repeated start, address,
data, ack/nack, stop: exact list); open-drain (no pad ever drives 1); SDA set-up after the
target lets SCL go; I2C fast-mode / standard-mode timing on the recording.
Run: make -C test TB=tb TESTS=test_targets WAVES=0 SIM_BUILD=sim_build/rtl_targets
"""
import os
import random

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge

from system_util import setup, wait_status
from models.pins import Pin
from models.i2c_eeprom import I2cBus
from models import spi_controller as SC
from models.i2c_controller import I2cController, regfile_script, regfile_model
from sigrok_decode import decode_i2c, decode_spi, sigrok_available
from test_protocols import VCD_DIR, PadRecorder, Program, GpioHiPin
from test_i2c import BusRecorder, measure

ST_EBREAK = 2
SEED = int(os.environ.get("PROTO_SEED", "1"))
INIT = [0x10, 0x21, 0x32, 0x43, 0x54, 0x65, 0x76, 0x87,
        0x98, 0xA9, 0xBA, 0xCB, 0xDC, 0xED, 0xFE, 0x0F]
F_CLK = 60e6

assert sigrok_available(("spi", "i2c")), "sigrok-cli with spi/i2c decoders is required"


async def wait_ready(dut, cycles=200_000):
    """The program sets uo_out[6] when it is set up (the SPI port cannot read DMEM while a
    thread runs)."""
    for _ in range(cycles // 16):
        await ClockCycles(dut.clk, 16)
        if Pin((dut.uo_out, 6)).read() == 1:
            return
    raise TimeoutError("the program never set its ready pin uo_out[6]")


# ------------------------------------------------------------------ SPI target
async def run_spi_target(dut, mode, half, n_ops, seed):
    rng = random.Random(seed)
    ops = SC.regfile_ops(rng, n_ops)
    frames = SC.regfile_frames(ops)
    ld = await setup(dut, div=4)
    prog = Program(ld, "spi_target")
    await prog.load()
    await prog.set("mode", mode)
    await prog.set("frames", len(frames))
    pins = {"sck": GpioHiPin(dut, ld.backend, 3), "mosi": GpioHiPin(dut, ld.backend, 4),
            "cs": GpioHiPin(dut, ld.backend, 5)}
    miso = Pin((dut.uo_out, 0))
    for nm, v in (("sck", mode >> 1), ("mosi", 0), ("cs", 1)):
        pins[nm].write(v)
    await ld.run(1)
    await wait_ready(dut)
    rec = PadRecorder({"sck": Pin((dut.ui_in, 3)), "mosi": Pin((dut.ui_in, 4)),
                       "cs": Pin((dut.ui_in, 5)), "miso": miso}).start()
    gap = 600                                    # CS# high time: the C loop requeues the words
    ev, samples = SC.plan(frames, mode, half, 400, gap)    # first CS# well after ready
    by_cycle = {}
    for c, nm, v in ev:
        by_cycle.setdefault(c, []).append((nm, v))
    want = {c for c, *_ in samples}
    bits = {}
    for c in range(ev[-1][0] + 1):
        if c in want:                            # read MISO at the edge, then make the edge
            bits[c] = miso.read()
        for nm, v in by_cycle.get(c, []):
            pins[nm].write(v)
        await RisingEdge(dut.clk)
    await ClockCycles(dut.clk, 50)
    vcd = rec.stop(f"spi_target_m{mode}_h{half}")
    await wait_status(ld, lambda s: s[0] == ST_EBREAK, timeout_frames=5000)
    got = SC.miso_bytes(frames, samples, [bits[c] for c, *_ in samples])
    replies, regs = SC.regfile_expect(ops, INIT)
    # 1. the controller's view
    assert [g[2] for f, g in zip(frames, got) if f[0] & 0x80] == replies, (got, replies)
    # 2. the program's view
    assert list(await prog.get_bytes("regs", 16)) == regs
    assert list(await prog.get_bytes("cmds", len(frames))) == [f[0] for f in frames]
    assert await prog.get("n_reads") == len(replies)
    # 3. sigrok on the pads, one transfer per CS# frame
    tr = decode_spi(vcd, clk="sck", mosi="mosi", miso="miso", cs="cs", mode=mode)
    # sigrok reports one empty transfer before the first CS# frame (the recording starts with
    # CS# high and MISO changes once, when the target loads its first word); drop only that
    if tr and not tr[0]:
        tr = tr[1:]
    assert [[w.mosi for w in t] for t in tr] == frames
    assert [[w.miso for w in t] for t in tr] == got
    return tr


@cocotb.test()
@cocotb.parametrize(mode=[0, 1, 2, 3])
async def test_spi_target_fastest(dut, mode):
    """Half period 6 cycles (SCK 5 MHz at 60 MHz), every mode, random register traffic."""
    await run_spi_target(dut, mode, 6, 8, SEED * 10 + mode)


@cocotb.test()
async def test_spi_target_slow(dut):
    """Half period 37 cycles, mode 3, more traffic."""
    await run_spi_target(dut, 3, 37, 12, SEED * 10 + 7)


# ------------------------------------------------------------------ I2C target
SDA, SCL = 0, 1                        # uio bits
CTL_SCL, CTL_SDA = 6, 5                # bench-only wires: the controller pulls SCL / SDA low
ADDR = 0x42


def expected_events(ops):
    ev = []
    for op in ops:
        if op[0] == "probe":
            ev += [("start", None), ("address-write", op[1]), ("nack", None), ("stop", None)]
            continue
        if op[0] in ("w", "r"):
            ev += [("start", None), ("address-write", ADDR), ("ack", None),
                   ("data-write", op[1]), ("ack", None)]
        if op[0] == "w":
            for b in op[2]:
                ev += [("data-write", b), ("ack", None)]
            ev.append(("stop", None))
    return ev


def expected_events_full(ops, reads):
    ev, k = [], 0
    for op in ops:
        if op[0] in ("probe", "w"):
            ev += expected_events([op])
            continue
        if op[0] == "r":
            ev += expected_events([op]) + [("repeat-start", None)]
            n = op[2]
        else:
            ev.append(("start", None))
            n = op[1]
        ev += [("address-read", ADDR), ("ack", None)]
        for i in range(n):
            ev += [("data-read", reads[k]), ("ack" if i + 1 < n else "nack", None)]
            k += 1
        ev.append(("stop", None))
    return ev


async def run_i2c_target(dut, ops, low, high, hold, period):
    ld = await setup(dut)
    prog = Program(ld, "i2c_target")
    await prog.load()
    await prog.set("transactions", len(ops))
    await prog.set("period", period)
    bus = I2cBus(sda=(dut.uio_in, SDA), scl=(dut.uio_in, SCL))
    bus.add_sda(out=(dut.uio_out, SDA), oe=(dut.uio_oe, SDA), name="chip_sda")
    bus.add_scl(out=(dut.uio_out, SCL), oe=(dut.uio_oe, SCL), name="chip_scl")
    bus.add_sda(drive_low=(dut.uio_in, CTL_SDA), name="ctl_sda")
    bus.add_scl(drive_low=(dut.uio_in, CTL_SCL), name="ctl_scl")
    p_scl, p_sda = Pin((dut.uio_in, CTL_SCL)), Pin((dut.uio_in, CTL_SDA))
    b_scl, b_sda = Pin((dut.uio_in, SCL)), Pin((dut.uio_in, SDA))
    p_scl.write(0)
    p_sda.write(0)
    bus.start()
    await ld.run(1)
    await wait_ready(dut)
    rec = BusRecorder(dut).start()
    ctl = I2cController(regfile_script(ADDR, ops), low=low, high=high, hold=hold)
    n = 0
    while not ctl.done:                          # one controller step per cycle, mid-cycle
        await FallingEdge(dut.clk)
        sl, dl = ctl.step(b_scl.read(), b_sda.read())
        p_scl.write(int(sl))
        p_sda.write(int(dl))
        n += 1
        assert n < 3_000_000, "controller did not finish"
    await ClockCycles(dut.clk, 100)
    rec._sample()
    rec.stop()
    s = await wait_status(ld, lambda s: s[0] == ST_EBREAK, timeout_frames=5000)
    assert s[0] == ST_EBREAK
    bus.stop()
    want, regs, stops = regfile_model(ops, INIT)
    # 1. the controller's view
    assert ctl.data == want, (ctl.data, want)
    probes = sum(op[0] == "probe" for op in ops)
    assert ctl.acks.count(False) == probes
    # 2. the program
    assert list(await prog.get_bytes("regs", 16)) == regs
    assert await prog.get("n_stop") == stops and await prog.get("n_nack") == probes
    # 3. open drain
    assert not bus.violations and not rec.hard_ones, (bus.violations[:3], rec.hard_ones[:3])
    # 4. sigrok
    os.makedirs(VCD_DIR, exist_ok=True)
    vcd = os.path.join(VCD_DIR, f"i2c_target_{low}_{high}.vcd")
    rec.rec.write_vcd(vcd)
    got = [(e.kind, e.value) for e in decode_i2c(vcd, scl="scl", sda="sda")]
    exp = expected_events_full(ops, want)
    assert got == exp, "\n".join(f"{g} {e}" for g, e in zip(got, exp) if g != e)
    # 5. timing: SDA set-up after the target lets SCL go (PERIOD/2 + 1 cycles at least) and
    # everywhere at least the controller's own set-up, measured on the bus
    last_sda, held_before = None, False
    for c, scl, sda, chip_scl, _ in rec.edges:
        if last_sda is None or sda != last_sda[1]:
            last_sda = (c, sda)
        if held_before and not chip_scl and scl:
            assert c - last_sda[0] >= period // 2 + 1, (c, last_sda)
        held_before = bool(chip_scl)
    m = measure(rec.edges)
    assert len(m["starts"]) == sum(k in ("start", "repeat-start") for k, _ in exp)
    assert len(m["stops"]) == sum(k == "stop" for k, _ in exp)
    return ctl, m


I2C_OPS = [("w", 2, [0xDE, 0xAD]), ("r", 2, 3), ("probe", 0x50), ("rc", 2),
           ("w", 15, [0x11, 0x22, 0x33]), ("r", 14, 4)]


@cocotb.test()
async def test_i2c_target_fast(dut):
    """Simulation speed (40/40 cycles): writes, pointer + repeated START reads, current-address
    read, a NACKed probe; the target stretches SCL whenever its C code is not ready."""
    ctl, m = await run_i2c_target(dut, I2C_OPS, 40, 40, 8, 40)
    assert ctl.stretched > 0


@cocotb.test()
async def test_i2c_target_400k(dut):
    """400 kHz controller timing (tLOW 1.3 us, tHIGH 0.6 us at 60 MHz); data set-up >= 100 ns."""
    ctl, m = await run_i2c_target(dut, I2C_OPS[:3], 78, 37, 6, 40)
    assert min(m["su_dat"]) / F_CLK >= 100e-9


@cocotb.test()
async def test_i2c_target_100k(dut):
    """100 kHz controller timing (one write and one read): data set-up >= 250 ns."""
    ctl, m = await run_i2c_target(dut, [("w", 5, [0x77]), ("r", 5, 1)], 282, 240, 18, 40)
    assert min(m["su_dat"]) / F_CLK >= 250e-9
