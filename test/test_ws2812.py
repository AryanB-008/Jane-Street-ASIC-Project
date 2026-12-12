"""WS2812 LED chain driver in C on the full chip.

sw/examples/ws2812_chain.c is loaded over the SPI loader and runs on thread 0; the data line
is uo_out[4] (timed port 0). Checks, independent of each other:
- the program's results in DMEM (no underrun / late start);
- a WS2812 chain model (test/models/ws2812.py) decodes the pad by pulse widths with the
  datasheet tolerances (T0H 0.40 us +-150 ns, T1H 0.80 us +-150 ns, period 1.25 us +-600 ns,
  low times, reset >= 50 us) and must latch exactly the colours the program was given;
- exact cycles on the pad: every bit of a frame starts 75 cycles after the previous one,
  highs are exactly 25 / 50 cycles, frames start exactly as far apart as the program
  scheduled them (t_start), and the line is low >= the reset time between frames;
- sigrok's rgb_led_ws281x decoder on a real-time (60 MHz) recording of the pad.
Run: make -C test TB=tb TESTS=test_ws2812 WAVES=0 SIM_BUILD=sim_build/rtl_ws2812
"""
import os
import random

import cocotb

from system_util import CLK_NS, HERE, setup, wait_status
from test_system import build
from models.ws2812 import Ws2812Bench, Ws2812Chain
from realtime_vcd import sigrok, write_vcd

from metronome.elf import symbol  # noqa: E402
from metronome.iss import DMEM_BASE  # noqa: E402

PIN = 4                     # uo_out[4]
P = 25                      # cycles per sub-bit (bit = 75 cycles)
RESET = 4800                # cycles (80 us)


def dmem(elf, name):
    return 0x40_0000 + symbol(elf, name) - DMEM_BASE


def rgb_tuple(c):
    return ((c >> 16) & 0xFF, (c >> 8) & 0xFF, c & 0xFF)


async def run_chain(dut, n_leds, colours):
    frames = len(colours)
    ld = await setup(dut)
    elf = build("ws2812_chain")
    await ld.load_elf(elf)
    for k, v in (("n_leds", n_leds), ("frames", frames)):
        await ld.write_word(dmem(elf, k), v)
    for f, fr in enumerate(colours):
        for i, c in enumerate(fr):
            await ld.write_word(dmem(elf, "rgb") + 4 * (16 * f + i), c)
    chain = Ws2812Chain(n_leds)
    bench = Ws2812Bench((dut.uo_out, PIN), chain, CLK_NS).start()
    await ld.run(1)
    await wait_status(ld, lambda s: s[0] != 0, timeout_frames=100_000)
    bench.stop()
    res = [await ld.read_word(dmem(elf, "res") + 4 * f) for f in range(frames)]
    t_start = [await ld.read_word(dmem(elf, "t_start") + 4 * f) for f in range(frames)]
    assert await ld.read_word(dmem(elf, "done")) == 1
    return res, t_start, chain, bench


async def chain_test(dut, n_leds, frames, seed):
    rng = random.Random(seed)
    colours = [[rng.randrange(1 << 24) for _ in range(n_leds)] for _ in range(frames)]
    colours[0][0] = 0xFF00FF            # a few fixed ones: all-0 / all-1 bytes
    if n_leds > 1:
        colours[0][1] = 0x000000
    res, t_start, chain, bench = await run_chain(dut, n_leds, colours)
    # 1. program
    assert res == [0] * frames, res
    # 2. chain model (datasheet tolerances)
    assert not chain.errors, chain.errors[:5]
    assert chain.latched == [[rgb_tuple(c) for c in fr] for fr in colours]
    # 3. exact cycles on the pad
    for f, bits in enumerate(chain.bits):
        r0 = bits[0][0]
        assert [b[0] for b in bits] == [r0 + 3 * P * i for i in range(24 * n_leds)]
        assert all(b[1] == (2 * P if b[3] else P) for b in bits)
        assert r0 - chain.bits[0][0][0] == t_start[f] - t_start[0]
    for a, b in zip(chain.bits, chain.bits[1:]):
        assert b[0][0] - (a[-1][0] + a[-1][1]) >= RESET
    us = lambda c: c / 60.0  # noqa: E731
    dut._log.info("WS2812: %d LEDs x %d frames; T0H %.3f us, T1H %.3f us, bit %.3f us; "
                  "frame starts (pad cycles) %s, scheduled %s", n_leds, frames, us(P),
                  us(2 * P), us(3 * P), [fr[0][0] - chain.bits[0][0][0] for fr in chain.bits],
                  [t - t_start[0] for t in t_start])
    # 4. sigrok
    vcd = os.path.join(HERE, "sim_build", f"ws2812_{n_leds}x{frames}.vcd")
    os.makedirs(os.path.dirname(vcd), exist_ok=True)
    write_vcd(vcd, bench.edges, "din", bench.edges[-1][0] + 2 * RESET)
    got = [t for _, t in sigrok(vcd, "rgb_led_ws281x:din=din", "rgb_led_ws281x=rgb")]
    exp = ["#%06x" % c for fr in colours for c in fr]
    assert got == exp, (got, exp)


@cocotb.test()
async def test_ws2812_chain(dut):
    """5 LEDs, 2 frames."""
    await chain_test(dut, 5, 2, seed=1)


@cocotb.test()
async def test_ws2812_long_chain(dut):
    """16 LEDs (the example's maximum), 3 frames."""
    await chain_test(dut, 16, 3, seed=2)
