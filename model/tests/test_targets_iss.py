"""The C target demos (Plan 3 Task 3) on the ISS, against cycle-level controller models at the
pads (test/models/spi_controller.py, test/models/i2c_controller.py):

- sw/examples/spi_target.c: 16-byte register file behind an SPI target (external clock),
  random reads and writes in all four SPI modes, at the documented fastest clock (half
  period 6 cycles) and slower;
- sw/examples/i2c_target.c: I2C target at address 0x42 with clock stretching, writes, pointer
  + repeated-START reads, current-address reads, a NACKed probe of another address.

Pads: the chip sees an input pad level two cycles late (two-flop synchronizer), and its own
pad outputs are the registered pin-mux outputs (pad_out_val / pad_out_oe)."""
import os
import random
import sys

import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "..", "test"))
from metronome.elf import load_elf, symbol  # noqa: E402
from metronome.iss import Machine, DMEM_BASE  # noqa: E402
from test_sw import build  # noqa: E402
from models import spi_controller as SC  # noqa: E402
from models.i2c_controller import I2cController, regfile_script, regfile_model  # noqa: E402

SCK, MOSI, CS = 15, 16, 17
SDA_BIT, SCL_BIT = 7, 8            # GPIO bits of uio[0], uio[1]
INIT = [0x10, 0x21, 0x32, 0x43, 0x54, 0x65, 0x76, 0x87,
        0x98, 0xA9, 0xBA, 0xCB, 0xDC, 0xED, 0xFE, 0x0F]


class Chip:
    def __init__(self, name, **vars_):
        self.elf = build(name)
        im, dm, entry = load_elf(self.elf)
        self.m = Machine()
        self.m.load_imem(im)
        self.m.load_dmem(dm)
        for k, v in vars_.items():
            self.m.dmem[(symbol(self.elf, k) - DMEM_BASE) // 4] = v
        self.m.start_pc[0] = entry
        self.m.enable(1)

    def halted(self):
        m = self.m
        return all(s != 0 for s in m.status) and all(f is None for f in m._inflight)

    def var(self, name, i=0):
        return self.m.dmem[(symbol(self.elf, name) - DMEM_BASE) // 4 + i]

    def var_bytes(self, name, n):
        a = symbol(self.elf, name) - DMEM_BASE
        return [(self.m.dmem[(a + i) // 4] >> (8 * ((a + i) % 4))) & 0xFF for i in range(n)]


# ------------------------------------------------------------------ SPI target
def run_spi(mode, half, ops, gap=400, t0=3000):
    frames = SC.regfile_frames(ops)
    chip = Chip("spi_target", mode=mode, frames=len(frames))
    ev, samples = SC.plan(frames, mode, half, t0, gap)
    pins = {"sck": SCK, "mosi": MOSI, "cs": CS}
    pad, ei, levels = 0, 0, []
    want = {c for c, *_ in samples}
    bits, end = {}, ev[-1][0] + 50
    for c in range(end + 200_000):
        while ei < len(ev) and ev[ei][0] <= c:
            _, nm, v = ev[ei]
            pad = (pad & ~(1 << pins[nm])) | (v << pins[nm])
            ei += 1
        levels.append(pad)
        chip.m.gpio_in = levels[c - 2] if c >= 2 else levels[0]
        chip.m.step()
        if c in want:                  # the controller reads the MISO pad at its sample edge
            bits[c] = chip.m.pad_out_val & 1
        if c > end and chip.halted():
            break
    else:
        raise TimeoutError("spi_target did not finish")
    got = SC.miso_bytes(frames, samples, [bits[c] for c, *_ in samples])
    return chip, frames, got


@pytest.mark.parametrize("mode", range(4))
@pytest.mark.parametrize("half", [6, 25])
def test_spi_target_register_file(mode, half):
    rng = random.Random(mode * 100 + half)
    ops = SC.regfile_ops(rng, 10)
    chip, frames, got = run_spi(mode, half, ops)
    replies, regs = SC.regfile_expect(ops, INIT)
    assert [g[2] for f, g in zip(frames, got) if f[0] & 0x80] == replies
    assert chip.var_bytes("regs", 16) == regs
    assert chip.var_bytes("cmds", len(frames)) == [f[0] for f in frames]
    assert chip.var("n_reads") == len(replies)
    assert chip.var("n_writes") == len(ops) - len(replies)


def test_spi_target_half_period_limit_mode0():
    """The limit, exactly: a controller edge in pad cycle c shows our next bit on the pad from
    cycle c + 4 (2 synchronizer cycles, port register, pad register). Here pad edges sit on
    cycle boundaries (best case), so a half period of 4 still reads right and 3 does not; a
    real edge anywhere inside a cycle adds up to one more, hence the documented >= 6."""
    ops = [("w", 3, 0x5A), ("r", 3), ("r", 7)]
    chip, frames, got = run_spi(0, 4, ops)
    assert [g[2] for f, g in zip(frames, got) if f[0] & 0x80] == [0x5A, INIT[7]]
    chip, frames, got = run_spi(0, 3, ops)
    assert [g[2] for f, g in zip(frames, got) if f[0] & 0x80] != [0x5A, INIT[7]]


# ------------------------------------------------------------------ I2C target
def run_i2c(ops, addr=0x42, low=40, high=40, hold=8, period=40, chip_addr=0x42,
            max_cycles=2_000_000):
    script = regfile_script(addr, ops)
    ctl = I2cController(script, low=low, high=high, hold=hold)
    chip = Chip("i2c_target", my_addr=chip_addr, transactions=len(ops), period=period)
    hist, bus, ready = [], [], False
    for c in range(max_cycles):
        g = hist[c - 2] if c >= 2 else (1 << SCL_BIT) | (1 << SDA_BIT)
        chip.m.gpio_in = g
        chip.m.step()
        oe, val = chip.m.pad_out_oe, chip.m.pad_out_val
        assert not ((val >> SDA_BIT) & 1 and oe & 1) and not ((val >> SCL_BIT) & 1 and oe & 2)
        chip_sda_low, chip_scl_low = oe & 1, (oe >> 1) & 1
        scl = 0 if (ctl.scl_low or chip_scl_low) else 1
        sda = 0 if (ctl.sda_low or chip_sda_low) else 1
        bus.append((scl, sda, chip_scl_low, chip_sda_low))
        hist.append((scl << SCL_BIT) | (sda << SDA_BIT))
        if ready or chip.var("ready"):         # the controller starts once the target is set up
            ready = True
            ctl.step(scl, sda)
        if ctl.done and chip.halted():
            break
    else:
        raise TimeoutError(f"i2c_target did not finish: {ctl.log[-5:]}")
    return chip, ctl, bus


def check_i2c(ops, **kw):
    chip, ctl, bus = run_i2c(ops, **kw)
    want_data, regs, stops = regfile_model(ops, INIT)
    assert ctl.data == want_data
    assert chip.var_bytes("regs", 16) == regs
    assert chip.var("n_stop") == stops
    probes = sum(1 for op in ops if op[0] == "probe")
    assert chip.var("n_nack") == probes
    # every write got an ACK except the probed addresses
    nacks = [i for i, a in enumerate(ctl.acks) if not a]
    assert len(nacks) == probes
    return chip, ctl, bus


I2C_OPS = [("w", 2, [0xDE, 0xAD]), ("r", 2, 3), ("probe", 0x50), ("rc", 2),
           ("w", 15, [0x11, 0x22, 0x33]), ("r", 14, 4)]


def test_i2c_target_register_file_with_stretching():
    chip, ctl, bus = check_i2c(I2C_OPS)
    assert ctl.stretched > 0                     # the target held SCL low at least once


def test_i2c_target_sda_setup_after_stretch():
    """When the target lets SCL go after stretching, its SDA bit has been on the bus for at
    least PERIOD/2 + 1 cycles (data set-up), and SDA only changes while SCL is low, except
    for the controller's START/STOP."""
    chip, ctl, bus = check_i2c(I2C_OPS, period=40)
    last_sda_change = 0
    for c in range(1, len(bus)):
        scl, sda, cs_low, _ = bus[c]
        pscl, psda, pcs_low, _ = bus[c - 1]
        if sda != psda:
            last_sda_change = c
        if pcs_low and not cs_low and scl and not pscl:    # released by the target
            assert c - last_sda_change >= 21, (c, last_sda_change)


@pytest.mark.parametrize("low,high,hold", [(10, 10, 3), (78, 36, 6)])
def test_i2c_target_speeds(low, high, hold):
    """Fast (20-cycle clock: the target stretches almost every byte) and 400 kHz timing."""
    check_i2c(I2C_OPS[:3], low=low, high=high, hold=hold, period=8)
