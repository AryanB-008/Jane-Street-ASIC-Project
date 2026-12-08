"""C runtime tests (Plan 1, Task 3): build real C programs and run them on the ISS."""
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
SW = os.path.abspath(os.path.join(HERE, "..", "..", "sw"))

from metronome.elf import load_elf, symbol  # noqa: E402
from metronome.iss import Machine, HALT_EBREAK, DMEM_BASE  # noqa: E402


def build(name):
    elf = os.path.join(SW, "build", f"{name}.elf")
    subprocess.run(["make", "-s", "-C", SW, f"build/{name}.elf", f"build/{name}.imem.hex"],
                   check=True)
    return elf


def run_elf(elf, max_cycles=200_000):
    im, dm, entry = load_elf(elf)
    m = Machine()
    m.load_imem(im)
    m.load_dmem(dm)
    m.start_pc[0] = entry
    m.enable(1)
    m.run_until_halted(max_cycles)
    return m


def word(m, elf, name, index=0):
    return m.dmem[(symbol(elf, name) - DMEM_BASE) // 4 + index]


def test_smoke():
    elf = build("smoke")
    m = run_elf(elf, 20_000)
    assert m.status[0] == HALT_EBREAK
    assert word(m, elf, "result") == 0x600D
    size = subprocess.run(["riscv-none-elf-size", elf], capture_output=True, text=True,
                          check=True).stdout.splitlines()[1].split()
    assert int(size[0]) < 512, size


def test_threads():
    elf = build("threads")
    m = run_elf(elf)
    assert m.status == [HALT_EBREAK] * 4
    assert [word(m, elf, "results", h) for h in range(4)] == [1, 2, 3, 4]
    # each thread used its own stack: sp of thread h ends at top - 512*h
    top = DMEM_BASE + 4096
    assert [m.regs[h][2] for h in range(4)] == [top - 512 * h for h in range(4)]


def c_div(a, b):
    q = abs(a) // abs(b)
    return q if (a < 0) == (b < 0) else -q


@pytest.mark.parametrize("dummy", [0])
def test_mul_div_libgcc(dummy):
    elf = build("muldiv")
    m = run_elf(elf)
    a, b, ua, ub = -1234567, 89, 4000000000, 7
    s32 = lambda v: (v + 2**31) % 2**32 - 2**31  # noqa: E731
    expect = [s32(a * b), c_div(a, b), a - b * c_div(a, b), s32(ua // ub), ua % ub,
              s32(ua * ub)]
    got = [s32(word(m, elf, "out", i)) for i in range(6)]
    assert got == expect
