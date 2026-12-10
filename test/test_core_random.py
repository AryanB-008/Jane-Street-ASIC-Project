"""Random-program lockstep (Plan 1, Task 5 step 5). Seeds from RANDOM_SEEDS, e.g. "0-49" or
"3,17,40-45" (default 0-49). scripts/run-tests.sh splits the seeds across parallel shards.

RANDOM_PORTS=1 runs gen_program(seed, ports=True) instead: the same random code plus timed-port
atoms (each thread drives its own port), with changing levels on gpio_in bits 7..19 so WAITs and
RX see activity. lockstep.py compares every retired instruction and every pad value / output
enable, every cycle."""
import os
import sys

import cocotb

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "model"))
sys.path.insert(0, HERE)

from lockstep import run_lockstep  # noqa: E402
from metronome.rgen import gen_program  # noqa: E402


def parse_seeds(spec):
    seeds = []
    for part in spec.split(","):
        if "-" in part:
            a, b = part.split("-")
            seeds += range(int(a), int(b) + 1)
        elif part.strip():
            seeds.append(int(part))
    return seeds


SEEDS = parse_seeds(os.environ.get("RANDOM_SEEDS", "0-49"))
PORTS = os.environ.get("RANDOM_PORTS", "0") == "1"


@cocotb.test()
@cocotb.parametrize(seed=SEEDS)
async def test_random_lockstep(dut, seed):
    p = gen_program(seed, ports=PORTS)
    trace, m = await run_lockstep(dut, p.imem, p.dmem, start_mask=p.mask, start_pc=p.start_pc,
                                  inputs=p.inputs)
    assert len(trace) > (50 if PORTS else 100)
