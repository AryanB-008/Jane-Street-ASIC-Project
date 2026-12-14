"""Debug port on every thread (full chip, SPI loader). Mutation testing (Plan 2 Task 10) found
that test_system exercised step / PC write / halt / register write mostly on one thread, so
mutants breaking them on the other threads survived. Every check here loops over all four
threads, with random register data.

- test_regs_and_pc_all_threads: write x1..x15 and the PC of each halted thread with random
  values, read everything back; writes to one thread never show up in another.
- test_step_each_thread: each thread in turn single-steps a two-instruction loop; PC and the
  counter register follow exactly, and the other threads do not move.
- test_halt_one_running_thread: all four threads count in loops; RUN masks that halt exactly
  one thread at a time (and masks that keep already running threads running) stop only that
  thread, whose PC and counter then stay fixed while the others keep counting.
"""
import random

import cocotb
from cocotb.triggers import ClockCycles

from system_util import setup

from metronome.enc import *  # noqa: E402,F403

ST_RUNNING, ST_HALTED = 0, 1


def words_bytes(words):
    return b"".join(w.to_bytes(4, "little") for w in words)


# thread h counts in x(h+1) by h+1: four independent loops at byte 0, 8, 16, 24
LOOPS = [addi(1, 1, 1), jal(0, -4), addi(2, 2, 2), jal(0, -4),
         addi(3, 3, 3), jal(0, -4), addi(4, 4, 4), jal(0, -4)]


async def load(ld, words):
    await ld.halt()
    await ld.write(0x00_0000, words_bytes(words))
    for h in range(4):
        await ld.write_pc(h, 8 * h)


@cocotb.test()
async def test_regs_and_pc_all_threads(dut):
    ld = await setup(dut)
    rng = random.Random(11)
    await load(ld, LOOPS)
    model = {}
    for h in range(4):
        for r in range(1, 16):
            v = rng.getrandbits(32)
            await ld.write_reg(h, r, v)
            model[h, r] = v
        pc = 4 * rng.randrange(0, 1024)
        await ld.write_pc(h, pc)
        model[h, "pc"] = pc
    for h in range(4):
        assert await ld.read_pc(h) == model[h, "pc"], h
        for r in range(1, 16):
            assert await ld.read_reg(h, r) == model[h, r], (h, r)
        assert await ld.read_reg(h, 0) == 0
    # a second pattern (all bits flipped) so every data bit is written both ways
    for h in range(4):
        for r in range(1, 16):
            await ld.write_reg(h, r, model[h, r] ^ 0xFFFF_FFFF)
    for h in range(4):
        for r in range(1, 16):
            assert await ld.read_reg(h, r) == model[h, r] ^ 0xFFFF_FFFF, (h, r)


@cocotb.test()
async def test_step_each_thread(dut):
    ld = await setup(dut)
    await load(ld, LOOPS)
    for h in range(4):
        await ld.write_reg(h, h + 1, 1000 * h)
    for h in range(4):
        base, r, inc = 8 * h, h + 1, h + 1
        before = {(g, "pc"): await ld.read_pc(g) for g in range(4)}
        before.update({(g, g + 1): await ld.read_reg(g, g + 1) for g in range(4)})
        for k in range(5):                              # addi, jal, addi, jal, addi
            await ld.step(h)
            n_add = (k + 2) // 2
            assert await ld.read_reg(h, r) == 1000 * h + inc * n_add, (h, k)
            assert await ld.read_pc(h) == base + (4 if k % 2 == 0 else 0), (h, k)
            assert await ld.status() == [ST_HALTED] * 4
        for g in range(4):
            if g != h:
                assert await ld.read_pc(g) == before[g, "pc"], (h, g)
                assert await ld.read_reg(g, g + 1) == before[g, g + 1], (h, g)
        await ld.write_pc(h, base)                       # back to the loop start


@cocotb.test()
async def test_halt_one_running_thread(dut):
    ld = await setup(dut)
    await load(ld, LOOPS)
    await ld.run(0xF)
    await ClockCycles(dut.clk, 100)
    await ld.run(0xF)                     # mask keeps every running thread running
    assert await ld.status() == [ST_RUNNING] * 4
    for h in range(4):
        await ld.halt()
        base = [await ld.read_reg(g, g + 1) for g in range(4)]
        await ld.run(0xF)
        await ClockCycles(dut.clk, 50)
        await ld.run(0xF & ~(1 << h))     # halt thread h only, while it runs
        st = await ld.status()
        assert st == [ST_HALTED if g == h else ST_RUNNING for g in range(4)], (h, st)
        pc, v = await ld.read_pc(h), await ld.read_reg(h, h + 1)   # h halted: readable
        assert v != base[h], h            # it did run before the halt
        await ClockCycles(dut.clk, 200)
        await ld.halt()
        assert await ld.read_pc(h) == pc and await ld.read_reg(h, h + 1) == v, h
        later = [await ld.read_reg(g, g + 1) for g in range(4)]
        assert all(later[g] != base[g] for g in range(4) if g != h), (h, base, later)

    assert await ld.status() == [ST_HALTED] * 4
