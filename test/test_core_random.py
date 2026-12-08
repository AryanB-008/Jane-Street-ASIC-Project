"""Random-program lockstep (Plan 1, Task 5 step 5). Seeds from RANDOM_SEEDS, e.g. "0-49" or
"3,17,40-45" (default 0-49). scripts/run-tests.sh splits the seeds across parallel shards."""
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


@cocotb.test()
@cocotb.parametrize(seed=SEEDS)
async def test_random_lockstep(dut, seed):
    p = gen_program(seed)
    trace, m = await run_lockstep(dut, p.imem, p.dmem, start_mask=p.mask, start_pc=p.start_pc)
    assert len(trace) > 100
