"""mt_crc tests (Plan 2, Task 7): RTL against the Python model (model/metronome/crc.py)
bit for bit, the standard CRC check values through the RTL, collisions and reset."""
import os
import random
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "model"))

from metronome.crc import CATALOG, CHECK_MESSAGE, Crc  # noqa: E402

SEED = int(os.environ.get("CRC_SEED", "12345"))


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    await FallingEdge(dut.clk)
    dut.rst_n.value = 0
    await cycle(dut)
    dut.rst_n.value = 1


async def cycle(dut, cfg=None, poly=None, value=None, bit=None):
    """Drive one cycle (inputs set on the falling edge, sampled at the rising edge) and
    return at the next falling edge."""
    dut.cfg_we.value = cfg is not None
    dut.cfg_wdata.value = cfg or 0
    dut.poly_we.value = poly is not None
    dut.poly_wdata.value = poly or 0
    dut.val_we.value = value is not None
    dut.val_wdata.value = value or 0
    dut.bit_valid.value = bit is not None
    dut.bit_in.value = bit or 0
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)


def state(dut):
    return (dut.cfg.value.to_unsigned(), dut.poly.value.to_unsigned(),
            dut.value.value.to_unsigned())


def mstate(m):
    return (m.cfg, m.poly, m.value)


async def run_both(dut, m, **ev):
    await cycle(dut, **ev)
    m.cycle(**ev)
    got, exp = state(dut), mstate(m)
    assert got == exp, (f"after {ev}: rtl {[hex(x) for x in got]} != model "
                        f"{[hex(x) for x in exp]}")


@cocotb.test()
async def test_reset(dut):
    await start(dut)
    await cycle(dut, cfg=0x1FF, poly=0xFFFFFFFF, value=0xFFFFFFFF)
    assert state(dut) == (0x1BF, 0xFFFFFFFF, 0x1)      # value masked with the old width 1
    await cycle(dut, value=0xFFFFFFFF)
    assert state(dut) == (0x1BF, 0xFFFFFFFF, 0xFFFFFFFF)
    dut.rst_n.value = 0
    await cycle(dut, cfg=0x1F, poly=1, value=5, bit=1)  # synchronous reset beats everything
    assert state(dut) == (0, 0, 0)
    dut.rst_n.value = 1
    await cycle(dut, value=0xFFFF)                     # width 1 after reset
    assert state(dut) == (0, 0, 1)


@cocotb.test()
async def test_catalog_check_values(dut):
    """The published '123456789' check values, computed by the RTL."""
    await start(dut)
    for name, spec in sorted(CATALOG.items()):
        await cycle(dut, cfg=spec.cfg() | (1 << 7), poly=spec.poly_reg())
        await cycle(dut, value=spec.init)
        for b in spec.bits(CHECK_MESSAGE):
            await cycle(dut, bit=b)
        got = dut.value.value.to_unsigned() ^ spec.xorout
        assert got == spec.check, f"{name}: {got:#x} != {spec.check:#x}"
        dut._log.info(f"{name}: {got:#x} OK")


@cocotb.test()
async def test_collisions(dut):
    """A VALUE write in the same cycle as a bit wins; CFG/POLY writes in the same cycle as a
    bit apply after it (the bit uses the old configuration)."""
    await start(dut)
    m = Crc()
    await run_both(dut, m, cfg=7, poly=0x07)
    await run_both(dut, m, value=0x80)
    await run_both(dut, m, value=0x12, bit=1)
    assert state(dut)[2] == 0x12
    await run_both(dut, m, bit=1)
    assert state(dut)[2] == 0x23
    await run_both(dut, m, cfg=0x20 | 15, poly=0xA001, bit=1)    # bit with the old cfg/poly
    await run_both(dut, m, bit=0)
    await run_both(dut, m, cfg=31, poly=0x04C11DB7, value=0xFFFFFFFF, bit=1)
    assert state(dut)[2] == 0xFFFF                     # masked with the old width (16)
    for b in (1, 0, 1, 1):
        await run_both(dut, m, bit=b)


@cocotb.test()
async def test_random_vs_model(dut):
    """Random configurations, polynomials, widths and messages, compared every cycle."""
    await start(dut)
    rng = random.Random(SEED)
    m = Crc()
    bits = 0
    for _ in range(400):
        w = rng.choice([1, 2, 3, 5, 7, 8, 15, 16, 24, 31, 32, rng.randint(1, 32)])
        cfg = (w - 1) | rng.getrandbits(1) << 5 | rng.getrandbits(3) << 6
        await run_both(dut, m, cfg=cfg, poly=rng.getrandbits(32))
        await run_both(dut, m, value=rng.getrandbits(32))
        for _ in range(rng.randint(0, 120)):
            r = rng.random()
            if r < 0.75:
                await run_both(dut, m, bit=rng.getrandbits(1))
                bits += 1
            elif r < 0.85:
                await run_both(dut, m)                 # idle cycle
            else:                                      # occasional mid-stream event
                k = rng.randrange(4)
                if k == 0:
                    ev = {"value": rng.getrandbits(32)}
                elif k == 1:
                    ev = {"poly": rng.getrandbits(32)}
                elif k == 2:
                    ev = {"cfg": rng.getrandbits(9)}
                else:
                    ev = {"cfg": rng.getrandbits(9), "poly": rng.getrandbits(32),
                          "value": rng.getrandbits(32)}
                if rng.random() < 0.5:
                    ev["bit"] = rng.getrandbits(1)
                    bits += 1
                await run_both(dut, m, **ev)
    dut._log.info(f"seed {SEED}: {bits} bits compared")
    assert bits > 10000
