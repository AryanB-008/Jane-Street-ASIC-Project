"""The random generator's programs must terminate on the ISS and exercise every kind."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from metronome.decode import decode  # noqa: E402
from metronome.iss import Machine, RUNNING  # noqa: E402
from metronome.rgen import gen_program  # noqa: E402


def run(p, max_cycles=200_000):
    m = Machine()
    m.load_imem(p.imem)
    m.load_dmem(p.dmem)
    m.start_pc = list(p.start_pc)
    m.enable(p.mask)
    return m, m.run_until_halted(max_cycles)


@pytest.mark.parametrize("seed", range(200))
def test_terminates(seed):
    m, tr = run(gen_program(seed))
    assert all(s != RUNNING for s in m.status)


def test_covers_every_op():
    ops = set()
    for seed in range(100):
        p = gen_program(seed)
        _, tr = run(p)
        ops |= {decode(t.insn).op for t in tr}
    expected = {"lui", "auipc", "jal", "jalr", "beq", "bne", "blt", "bge", "bltu", "bgeu",
                "lb", "lh", "lw", "lbu", "lhu", "sb", "sh", "sw", "addi", "slti", "sltiu",
                "xori", "ori", "andi", "slli", "srli", "srai", "add", "sub", "sll", "slt",
                "sltu", "xor", "srl", "sra", "or", "and", "fence", "ebreak", "csrrs", "illegal"}
    assert expected <= ops, expected - ops
