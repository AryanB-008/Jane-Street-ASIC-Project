"""Pin-mux conflicts, RTL in lockstep with the ISS on every pad every cycle. Mutation testing
(Plan 2 Task 10) found pin-claim situations no test built: three or four ports on one pin, a
port's data pin equal to another port's clock pin, open-drain clock pins on uio, pins >= 15
next to claimed pins. The rule (model/metronome/ports.py): lowest port number wins, and within
a port the data pin is claimed before the clock pin; open-drain applies to uio pins only.

- directed programs for each situation, with transfers running so levels and output enables
  toggle while the conflict is in place, and ports disabled one by one so the next claimant
  takes over;
- random conflict configurations: every port picks its data and clock pins from a small set
  (so they collide often), random clock enable / open-drain / idle level / clock polarity,
  and sends a word.
"""
import os
import random
import sys

import cocotb

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "model"))
sys.path.insert(0, os.path.join(HERE, "..", "model", "tests"))
sys.path.insert(0, HERE)

from lockstep import run_lockstep  # noqa: E402
from metronome.enc import EBREAK, li  # noqa: E402
from metronome import ports as P  # noqa: E402
from test_ports import prog, cfg, setreg, BASE, R_PORT  # noqa: E402


def wrap(*items):
    return prog(li(R_PORT, BASE), *items, EBREAK)


def start(port, period, width, word):
    return [setreg(P.PERIOD, period, port=port), setreg(P.WIDTH, width, port=port),
            setreg(P.TX, word, port=port)]


def disable(port):
    return setreg(P.CFG, 0, port=port)


PROGRAMS = {
    # 3 and 4 ports on pin 5 (uo_out) and pin 10 (uio); then disable from the lowest up
    "four_on_one_pin": wrap(
        *[setreg(P.CFG, cfg(out=5, idle=p & 1), port=p) for p in range(4)],
        *[x for p in range(4) for x in start(p, 3 + p, 6, 0x2D ^ p)],
        disable(0), disable(1), disable(2)),
    "three_on_uio_od": wrap(
        *[setreg(P.CFG, cfg(out=10, od=p != 1, idle=1), port=p) for p in range(1, 4)],
        *[x for p in range(1, 4) for x in start(p, 2 + p, 8, 0x5A + p)],
        disable(1), disable(2)),
    # data pin of port 1 = clock pin of port 0, and the reverse on another pin
    "data_eq_clock": wrap(
        setreg(P.CFG, cfg(out=2, clk=9, clk_en=1, cpol=1), port=0),
        setreg(P.CFG, cfg(out=9, clk=2, clk_en=1), port=1),
        *start(0, 4, 8, 0xA5), *start(1, 6, 8, 0x3C),
        disable(0)),
    "clock_eq_clock": wrap(
        setreg(P.CFG, cfg(out=1, clk=12, clk_en=1, cpha=1), port=2),
        setreg(P.CFG, cfg(out=3, clk=12, clk_en=1, cpol=1), port=3),
        *start(2, 4, 6, 0x15), *start(3, 2, 6, 0x2A),
        disable(2)),
    # a port whose own clock pin equals its data pin: data claims first
    "own_clock_on_data": wrap(
        setreg(P.CFG, cfg(out=11, clk=11, clk_en=1), port=1), *start(1, 4, 8, 0x96)),
    # open-drain clock on uio (drive low / release), and open-drain on uo_out (ignored)
    "od_clock_uio": wrap(
        setreg(P.CFG, cfg(out=13, clk=14, clk_en=1, od=1, cpol=1, idle=1), port=0),
        setreg(P.CFG, cfg(out=4, clk=8, clk_en=1, od=1), port=3),
        *start(0, 4, 8, 0x5A), *start(3, 6, 8, 0xC3)),
    # pins >= 15 (input-only / none) next to real claims: nothing driven for them
    "pins_15_and_up": wrap(
        setreg(P.CFG, cfg(out=15, clk=7, clk_en=1), port=0),
        setreg(P.CFG, cfg(out=19, clk=21, clk_en=1), port=1),
        setreg(P.CFG, cfg(out=31, clk=14, clk_en=1, od=1), port=2),
        setreg(P.CFG, cfg(out=7, clk=30, clk_en=1), port=3),
        *[x for p in range(4) for x in start(p, 3, 5, 0x11 * (p + 1))]),
}

PINS = (0, 3, 6, 7, 9, 12, 14, 15, 20, 31)


def random_program(seed):
    rng = random.Random(seed)
    items = []
    for p in range(4):
        c = cfg(out=rng.choice(PINS), clk=rng.choice(PINS), clk_en=rng.random() < 0.7,
                od=rng.random() < 0.4, idle=rng.getrandbits(1), cpol=rng.getrandbits(1),
                cpha=rng.getrandbits(1), lsb=rng.getrandbits(1), en=rng.random() < 0.85)
        items.append(setreg(P.CFG, c, port=p))
    for p in range(4):
        items += start(p, rng.randint(2, 7), rng.randint(3, 10), rng.getrandbits(10))
    if rng.random() < 0.5:
        items.append(disable(rng.randrange(4)))
    return wrap(*items)


PIN_SEEDS = os.environ.get("PIN_SEEDS", "0-23")
SEEDS = [s for part in PIN_SEEDS.split(",") if part
         for s in (range(int(part.split("-")[0]), int(part.split("-")[1]) + 1)
                   if "-" in part else [int(part)])]


@cocotb.test()
@cocotb.parametrize(name=sorted(PROGRAMS))
async def test_pin_conflict(dut, name):
    await run_lockstep(dut, PROGRAMS[name], max_cycles=3000)


@cocotb.test()
@cocotb.parametrize(seed=SEEDS)
async def test_pin_conflict_random(dut, seed):
    await run_lockstep(dut, random_program(seed), max_cycles=3000)
