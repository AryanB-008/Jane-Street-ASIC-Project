"""Core tests (Plan 1, Task 5): RTL in lockstep with the ISS, plus RTL-only timing checks."""
import os
import subprocess
import sys

import cocotb

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "model"))
sys.path.insert(0, HERE)

from lockstep import run_lockstep, u  # noqa: E402
from metronome.elf import load_elf, symbol  # noqa: E402
from metronome.enc import *  # noqa: E402,F403
from metronome.iss import RUNNING, HALT_EBREAK, DMEM_BASE  # noqa: E402

SW = os.path.abspath(os.path.join(HERE, "..", "sw"))


def build(name):
    subprocess.run(["make", "-s", "-C", SW, f"build/{name}.elf"], check=True)
    return os.path.join(SW, "build", f"{name}.elf")


def prog(*items):
    out = []
    for it in items:
        out.extend(it if isinstance(it, list) else [it])
    return out


async def run_c(dut, name, mask=1):
    elf = build(name)
    im, dm, entry = load_elf(elf)
    trace, m = await run_lockstep(dut, im, dm, start_mask=mask, start_pc=(entry,) * 4)
    return elf, trace, m


@cocotb.test()
async def test_smoke_lockstep(dut):
    elf, trace, m = await run_c(dut, "smoke")
    assert m.status[0] == HALT_EBREAK
    assert m.dmem[(symbol(elf, "result") - DMEM_BASE) // 4] == 0x600D


@cocotb.test()
async def test_threads_lockstep(dut):
    elf, trace, m = await run_c(dut, "threads")
    assert m.status == [HALT_EBREAK] * 4
    base = (symbol(elf, "results") - DMEM_BASE) // 4
    assert m.dmem[base:base + 4] == [1, 2, 3, 4]


@cocotb.test()
async def test_mul_div_lockstep(dut):
    elf, trace, m = await run_c(dut, "muldiv")
    assert m.status[0] == HALT_EBREAK


@cocotb.test()
async def test_x0_hardwired(dut):
    words = prog(addi(0, 0, 5), lui(0, 1), lui(1, 0x10000), lw(0, 1, 0), jal(0, 4),
                 add(2, 0, 0), csrr(0, CSR_MHARTID), EBREAK)
    trace, m = await run_lockstep(dut, words, [0x12345678], start_mask=0xF)
    writers = {words[2], words[5]}                  # lui x1 and add x2 really write
    assert all(t.rd == 0 for t in trace if t.insn not in writers)
    assert all(m.regs[h][2] == 0 for h in range(4))


@cocotb.test()
async def test_all_instruction_kinds(dut):
    """One program touching every instruction, on all four threads at once."""
    words = prog(
        li(1, 0x8000_00F0), addi(2, 0, 4), lui(3, 0x10000), csrr(4, CSR_MHARTID),
        slli(5, 4, 4), add(3, 3, 5),                  # x3 = DMEM + 16*hart
        sll(6, 1, 2), srl(7, 1, 2), sra(8, 1, 2), srli(9, 1, 3), srai(10, 1, 3),
        xor(11, 1, 2), or_(12, 1, 2), and_(13, 1, 2), slt(14, 1, 2), sltu(15, 1, 2),
        slti(6, 1, -1), sltiu(7, 2, 5), xori(8, 1, -1), ori(9, 2, 0x7F0), andi(10, 1, 0xF0),
        sub(11, 2, 1), auipc(12, 3),
        sw(1, 3, 0), sh(2, 3, 4), sb(1, 3, 7), sh(1, 3, 10),
        lw(6, 3, 0), lh(7, 3, 2), lhu(8, 3, 2), lb(9, 3, 3), lbu(10, 3, 3), lw(11, 3, 4),
        lw(12, 3, 8),
        beq(1, 1, 8), EBREAK, bne(1, 2, 8), EBREAK, blt(1, 2, 8), EBREAK, bge(2, 1, 8), EBREAK,
        bltu(2, 1, 8), EBREAK, bgeu(1, 2, 8), EBREAK,
        beq(1, 2, 8), bne(1, 1, 8), blt(2, 1, 8), bge(1, 2, 8), bltu(1, 2, 8), bgeu(2, 1, 8),
        FENCE, csrr(13, CSR_CYCLE), csrr(14, CSR_TIME),
        jal(15, 8), EBREAK, auipc(5, 0), jalr(6, 5, 12), EBREAK, EBREAK, EBREAK)
    trace, m = await run_lockstep(dut, words, start_mask=0xF)
    assert m.status == [HALT_EBREAK] * 4
    assert all(m.pc[h] == 4 * (len(words) - 2) for h in range(4))


FAULTS = [
    [0x0000_0000], [ECALL], [addi(0, 0, 0) | (16 << 7)], [csrrw(1, CSR_CYCLE, 0)],
    [csrrs(1, CSR_CYCLE, 1)], [csrr(1, 0x300)], [0x0000_100F], [0x0200_0033],
    [0x0000_4023], [0x0000_3003], [0x0000_2063], [0x4000_1033],
    prog(lui(1, 0x10000), lw(2, 1, 2)), prog(lui(1, 0x10000), sh(2, 1, 1)),
    prog(lui(1, 0x10000), lhu(2, 1, 3)),
    [jal(0, 6)], [jalr(0, 0, 2)], [beq(0, 0, 2)], [jal(0, 4096)], [jalr(0, 0, -4)],
    [sw(0, 0, 0)], [lw(1, 0, 0)], prog(lui(1, 0x30000), lw(2, 1, 0)),
    prog(lui(1, 0x10001), sw(0, 1, 0)), prog(lui(1, 0x20001), lw(2, 1, 0)),
]


@cocotb.test()
async def test_faults_lockstep(dut):
    """Each faulting program from the ISS tests, one thread per fault, in lockstep."""
    for i in range(0, len(FAULTS), 4):
        group = FAULTS[i:i + 4]
        words, starts = [], []
        for g in group:
            starts.append(4 * len(words))
            words += g
        words.append(sw(0, 0, 0))     # keeps the last group's addresses inside IMEM
        mask = (1 << len(group)) - 1
        starts += [0] * (4 - len(starts))
        trace, m = await run_lockstep(dut, words, start_mask=mask, start_pc=starts)
        assert all(m.status[h] >= 3 for h in range(len(group))), (i, m.status)
        assert sum(t.trap for t in trace) == len(group)


@cocotb.test()
async def test_last_imem_word_falls_off(dut):
    words = [NOP] * 1023 + [addi(1, 0, 1)]       # pc+4 = 4096 is outside IMEM
    trace, m = await run_lockstep(dut, words, start_pc=(4 * 1023, 0, 0, 0))
    assert trace[-1].trap == 1 and m.regs[0][1] == 0


@cocotb.test()
async def test_thread_independence(dut):
    """Thread 1 stops at once; threads 0, 2, 3 retire on exactly the same cycles as in a run
    where thread 1 never starts."""
    words = prog(addi(1, 1, 1), lui(2, 0x20000), sw(1, 2, 0x100), jal(0, -12), EBREAK)
    starts = (0, 16, 0, 0)
    t_all, _ = await run_lockstep(dut, words, start_mask=0xF, start_pc=starts,
                                  max_cycles=600, expect_halt=False)
    t_no1, _ = await run_lockstep(dut, words, start_mask=0xD, start_pc=starts,
                                  max_cycles=600, expect_halt=False)
    key = lambda t: (t.cycle, t.hart, t.pc, t.rd_wdata)  # noqa: E731
    a = [key(t) for t in t_all if t.hart != 1]
    b = [key(t) for t in t_no1]
    assert a == b and len(a) > 300


@cocotb.test()
async def test_wait_until_blocks(dut):
    words = prog(lui(1, 0x20000), addi(2, 0, 200), sw(2, 1, 0x204), addi(3, 0, 1), EBREAK)
    trace, m = await run_lockstep(dut, words)
    st = [t for t in trace if t.mem_wmask]
    assert len(st) == 1 and st[0].cycle == 203


@cocotb.test()
async def test_wait_until_past_and_wrap(dut):
    words = prog(lui(1, 0x20000), addi(2, 0, 0x10), sw(2, 1, 0x204), EBREAK)
    trace, m = await run_lockstep(dut, words, now0=0xFFFF_FFF0)
    st = [t for t in trace if t.mem_wmask][0]
    assert st.cycle == 4 + 0x20 + 3            # first thread-0 W slot with now >= 0x10
    trace, m = await run_lockstep(dut, words[:1] + [addi(2, 0, 5)] + words[2:], now0=1000)
    assert [t for t in trace if t.mem_wmask][0].cycle == 4 + 8 + 3
    words = prog(lui(1, 0x20000), li(2, 0x8000_0000), sw(2, 1, 0x204), EBREAK)
    trace, m = await run_lockstep(dut, words, max_cycles=300, expect_halt=False)
    assert m.status[0] == RUNNING and not any(t.mem_wmask for t in trace)


@cocotb.test()
async def test_gpio_registers(dut):
    words = prog(lui(1, 0x20000), li(2, -1), sw(2, 1, 0x100), sw(2, 1, 0x104),
                 lw(3, 1, 0x108), lw(4, 1, 0x100), lw(5, 1, 0x104), sb(0, 1, 0x100),
                 lw(6, 1, 0x200), lw(7, 1, 0x000), EBREAK)
    trace, m = await run_lockstep(dut, words, gpio_in=0x1_2345)
    assert m.regs[0][3] == 0x1_237F and m.gpio_out == 0xF_FF00 and m.gpio_oe == 0xFF
    assert u(dut.pad_val) == 0x7F00          # GPIO bits 0..14 reach the pads


@cocotb.test()
async def test_thread_enable_mmio(dut):
    """Thread 0 starts thread 1 through START_PC/THREAD_ENABLE; restart of a running thread
    is ignored; START_PC is masked to IMEM."""
    words = prog(lui(1, 0x20000), addi(2, 0, 36), sw(2, 1, 0x14), addi(2, 0, 3),
                 sw(2, 1, 0), li(3, -1), sw(3, 1, 0x18), lw(4, 1, 0x18), EBREAK,
                 csrr(1, CSR_MHARTID), EBREAK)
    trace, m = await run_lockstep(dut, words)
    assert m.status[:2] == [HALT_EBREAK, HALT_EBREAK] and m.regs[1][1] == 1
    assert m.regs[0][4] == 0xFFC
