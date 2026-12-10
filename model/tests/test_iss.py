"""Unit tests for the Metronome ISS (Plan 1, Task 2). Hand-encoded programs."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from metronome import iss  # noqa: E402
from metronome.enc import *  # noqa: E402,F403
from metronome.iss import (Machine, RUNNING, HALT_EBREAK, ERR_ILLEGAL,  # noqa: E402
                           ERR_MISALIGNED, ERR_ACCESS)

M32 = 0xFFFF_FFFF


def prog(*items):
    """Flatten words and lists of words (li returns a list)."""
    out = []
    for it in items:
        out.extend(it if isinstance(it, list) else [it])
    return out


def run1(words, cycles=None, setup=None, mask=1):
    m = Machine()
    m.load_imem(words)
    if setup:
        setup(m)
    m.enable(mask)
    trace = m.run(cycles) if cycles else m.run_until_halted(100_000)
    return m, trace


def test_addi_add_sub():
    m, _ = run1(prog(addi(1, 0, 5), addi(2, 0, -7), add(3, 1, 2), sub(4, 1, 2),
                     sub(5, 2, 1), EBREAK))
    r = m.regs[0]
    assert r[1] == 5 and r[2] == (-7) & M32
    assert r[3] == (-2) & M32 and r[4] == 12 and r[5] == (-12) & M32
    assert m.status[0] == HALT_EBREAK


def test_alu_logic_shifts_compares():
    m, _ = run1(prog(li(1, 0x8000_00F0), addi(2, 0, 4),
                     sll(3, 1, 2), srl(4, 1, 2), sra(5, 1, 2),
                     slli(6, 1, 1), srli(7, 1, 31), srai(8, 1, 31),
                     xor(9, 1, 2), or_(10, 1, 2), and_(11, 1, 2),
                     slt(12, 1, 2), sltu(13, 1, 2), slti(14, 1, 0), sltiu(15, 2, -1),
                     EBREAK))
    r = m.regs[0]
    a = 0x8000_00F0
    assert r[3] == (a << 4) & M32
    assert r[4] == a >> 4
    assert r[5] == 0xF800_000F
    assert r[6] == (a << 1) & M32 and r[7] == 1 and r[8] == M32
    assert r[9] == a ^ 4 and r[10] == a | 4 and r[11] == a & 4
    assert r[12] == 1 and r[13] == 0 and r[14] == 1 and r[15] == 1   # 4 <u 0xFFFFFFFF


@pytest.mark.parametrize("br,a,b,taken", [
    (beq, 5, 5, True), (beq, 5, 6, False),
    (bne, 5, 6, True), (bne, 5, 5, False),
    (blt, -1, 1, True), (blt, 1, -1, False), (blt, 3, 3, False),
    (bge, 1, -1, True), (bge, 3, 3, True), (bge, -1, 1, False),
    (bltu, 1, -1, True), (bltu, -1, 1, False),
    (bgeu, -1, 1, True), (bgeu, 3, 3, True), (bgeu, 1, -1, False),
])
def test_branches_all_six(br, a, b, taken):
    m, _ = run1(prog(li(1, a), li(2, b), br(1, 2, 8), addi(3, 0, 1), EBREAK))
    assert m.regs[0][3] == (0 if taken else 1)


def test_backward_branch_loop():
    # x1 counts down from 10, x2 counts iterations
    m, _ = run1(prog(addi(1, 0, 10), addi(2, 2, 1), addi(1, 1, -1), bne(1, 0, -8), EBREAK))
    assert m.regs[0][1] == 0 and m.regs[0][2] == 10


def test_lui_auipc_jal_jalr():
    m, _ = run1(prog(
        lui(1, 0x12345),        # 0
        auipc(2, 1),            # 4  -> 0x1004
        jal(3, 8),              # 8  -> x3 = 12, go to 16
        addi(6, 0, 99),         # 12 (skipped)
        addi(5, 0, 32),         # 16
        jalr(4, 5, 1),          # 20 -> target (32+1)&~1 = 32, x4 = 24
        addi(6, 0, 98),         # 24 (skipped)
        addi(6, 0, 97),         # 28 (skipped)
        EBREAK,                 # 32
    ))
    r = m.regs[0]
    assert r[1] == 0x1234_5000 and r[2] == 0x1004 and r[3] == 12 and r[4] == 24
    assert r[6] == 0 and m.pc[0] == 32


def test_load_store_byte_half_word_signext():
    def setup(m):
        m.load_dmem([0x8081_7F01, 0, 0])
    m, tr = run1(prog(
        lui(1, 0x10000),
        lb(2, 1, 0), lb(3, 1, 2), lbu(4, 1, 2), lh(5, 1, 0), lh(6, 1, 2), lhu(7, 1, 2),
        lw(8, 1, 0),
        li(9, 0xA1B2C3D4),
        sb(9, 1, 5), sh(9, 1, 10), sw(9, 1, 4),   # sw overwrites the sb at 5
        sb(9, 1, 11),
        EBREAK), setup=setup)
    r = m.regs[0]
    assert r[2] == 0x01 and r[3] == 0xFFFF_FF81 and r[4] == 0x81
    assert r[5] == 0x7F01 and r[6] == 0xFFFF_8081 and r[7] == 0x8081
    assert r[8] == 0x8081_7F01
    assert m.dmem[1] == 0xA1B2C3D4
    assert m.dmem[2] == 0xD4D4_0000      # sh low half at offset 10, then sb at 11
    stores = [t for t in tr if t.mem_wmask]
    assert [(t.mem_addr, t.mem_wmask) for t in stores] == [
        (0x1000_0005, 0b0010), (0x1000_000A, 0b1100), (0x1000_0004, 0b1111),
        (0x1000_000B, 0b1000)]
    assert stores[0].mem_wdata == 0x0000_D400


def test_x0_hardwired():
    def setup(m):
        m.load_dmem([0x1234_5678])
    for h in range(4):
        m, tr = run1(prog(addi(0, 0, 5), lui(0, 1), lui(1, 0x10000), lw(0, 1, 0),
                          jal(0, 4), add(2, 0, 0), csrr(0, CSR_MHARTID), EBREAK),
                     setup=setup, mask=1 << h)
        assert m.regs[h][0] == 0 and m.regs[h][2] == 0
        assert all(t.rd != 0 or t.rd_wdata == 0 for t in tr)


def test_csr_mhartid_cycle_time():
    m, tr = run1(prog(csrr(1, CSR_MHARTID), csrr(2, CSR_CYCLE), csrr(3, CSR_TIME), EBREAK),
                 mask=0xF)
    for h in range(4):
        assert m.regs[h][1] == h
        # 2nd insn of thread h fetched at 4+h, retires at 7+h; 3rd at 11+h
        assert m.regs[h][2] == 7 + h and m.regs[h][3] == 11 + h


def test_round_robin_retire_cycles():
    m, tr = run1(prog(addi(1, 0, 1), addi(2, 0, 2), EBREAK), mask=0xF)
    assert [t.cycle for t in tr] == list(range(3, 15))
    assert [t.hart for t in tr] == [0, 1, 2, 3] * 3


def test_ebreak_halts_only_that_thread():
    loop = prog(addi(1, 1, 1), jal(0, -4))           # threads 0,2,3: count forever
    words = loop + [EBREAK]                          # thread 1 starts at the ebreak (8)

    def run(mask):
        m = Machine()
        m.load_imem(words)
        m.start_pc[1] = 8
        m.enable(mask)
        return m, m.run(400)
    m, tr = run(0xF)
    assert m.status == [RUNNING, HALT_EBREAK, RUNNING, RUNNING]
    m2, tr2 = run(0b1101)
    others = [(t.cycle, t.hart, t.pc) for t in tr if t.hart != 1]
    assert others == [(t.cycle, t.hart, t.pc) for t in tr2]
    assert m.regs[0][1] == m2.regs[0][1] > 0


@pytest.mark.parametrize("words,code", [
    ([0x0000_0000], ERR_ILLEGAL),                    # all zeros
    ([ECALL], ERR_ILLEGAL),
    ([addi(0, 0, 0) | (16 << 7)], ERR_ILLEGAL),      # rd = x16 (not in RV32E)
    ([csrrw(1, CSR_CYCLE, 0)], ERR_ILLEGAL),
    ([csrrs(1, CSR_CYCLE, 1)], ERR_ILLEGAL),         # csrrs with rs1 != x0
    ([csrr(1, 0x300)], ERR_ILLEGAL),                 # mstatus not implemented
    ([0x0000_100F], ERR_ILLEGAL),                    # fence.i
    ([0x0000_0033 | (1 << 25)], ERR_ILLEGAL),        # mul (no M)
    (prog(lui(1, 0x10000), lw(2, 1, 2)), ERR_MISALIGNED),
    (prog(lui(1, 0x10000), sh(2, 1, 1)), ERR_MISALIGNED),
    ([jal(0, 6)], ERR_MISALIGNED),
    ([jalr(0, 0, 2)], ERR_MISALIGNED),
    ([beq(0, 0, 2)], ERR_MISALIGNED),
    ([jal(0, 4096)], ERR_ACCESS),                    # beyond 4 KB IMEM
])
def test_illegal_and_misaligned_status(words, code):
    m, tr = run1(prog(words))
    assert m.status[0] == code
    assert tr[-1].trap == 1 and tr[-1].rd == 0 and tr[-1].mem_wmask == 0
    assert m.pc[0] == 4 * (len(words) - 1)          # PC stays on the faulting instruction


def test_faulting_insn_commits_nothing():
    m, tr = run1(prog(addi(1, 0, 7), jal(1, 6)))     # jal with misaligned target
    assert m.regs[0][1] == 7 and m.status[0] == ERR_MISALIGNED


def test_imem_store_is_access_error():
    for words in ([sw(0, 0, 0)], [lw(1, 0, 0)], prog(lui(1, 0x30000), lw(2, 1, 0)),
                  prog(lui(1, 0x10001), sw(0, 1, 0))):   # just past 4 KB DMEM
        m, tr = run1(prog(words))
        assert m.status[0] == ERR_ACCESS, words
        assert m.imem[0] == words[0]                # IMEM unchanged


def test_wait_until_blocks_then_retires():
    m, tr = run1(prog(lui(1, 0x20000), addi(2, 0, 100), sw(2, 1, 0x204), addi(3, 0, 1),
                      EBREAK))
    st = [t for t in tr if t.mem_wmask]
    assert len(st) == 1                              # replays do not retire
    assert st[0].cycle == 103                        # first W slot of thread 0 with now >= 100
    assert tr[-2].cycle == 107 and m.regs[0][3] == 1


def test_wait_until_past_and_wrap():
    # wrap: now starts at 0xFFFF_FFF0; waiting for 0x10 means 0x20 cycles
    m, tr = run1(prog(lui(1, 0x20000), addi(2, 0, 0x10), sw(2, 1, 0x204), EBREAK),
                 setup=lambda m: setattr(m, "now", 0xFFFF_FFF0))
    st = [t for t in tr if t.mem_wmask][0]
    assert st.cycle == 35                            # c >= 0x20 and c % 4 == 3
    # past: now = 1000, waiting for 5 does not block
    m, tr = run1(prog(lui(1, 0x20000), addi(2, 0, 5), sw(2, 1, 0x204), EBREAK),
                 setup=lambda m: setattr(m, "now", 1000))
    assert [t for t in tr if t.mem_wmask][0].cycle == 11
    # "half the counter ahead" counts as future: (int32)(now - v) < 0
    m, tr = run1(prog(lui(1, 0x20000), li(2, 0x8000_0000), sw(2, 1, 0x204), EBREAK),
                 cycles=200)
    assert m.status[0] == RUNNING and not any(t.mem_wmask for t in tr)


def test_now_register_reads_counter():
    m, tr = run1(prog(lui(1, 0x20000), lw(2, 1, 0x200), EBREAK))
    assert m.regs[0][2] == 7


def test_gpio_out_oe_in():
    m, tr = run1(prog(lui(1, 0x20000), li(2, -1),
                      sw(2, 1, 0x100), sw(2, 1, 0x104), lw(3, 1, 0x108),
                      lw(4, 1, 0x100), lw(5, 1, 0x104), sb(0, 1, 0x100), EBREAK),
                 setup=lambda m: setattr(m, "gpio_in", 0xFFF1_2345))
    assert m.regs[0][3] == 0x1_237F                  # 20 pins; bits 0..6 read back GPIO_OUT
    assert m.regs[0][4] == 0xF_FFFF and m.regs[0][5] == 0xFF
    assert m.gpio_out == 0xF_FF00                    # byte store cleared bits 7:0
    assert m.gpio_oe == 0xFF


def test_thread_enable_starts_other_thread():
    # thread 0: START_PC[1] = 24; THREAD_ENABLE = 0b10; ebreak. Thread 1 at 24: x1 = hartid.
    m, tr = run1(prog(lui(1, 0x20000), addi(2, 0, 24), sw(2, 1, 0x14), addi(2, 0, 2),
                      sw(2, 1, 0), EBREAK, csrr(1, CSR_MHARTID), EBREAK))
    assert m.status[:2] == [HALT_EBREAK, HALT_EBREAK]
    assert m.regs[1][1] == 1
    t1 = [t for t in tr if t.hart == 1]
    en = [t for t in tr if t.hart == 0 and t.mem_addr == 0x2000_0000][0]
    # enable written in cycle en.cycle -> thread 1 fetches at its next slot after it
    first_fetch = next(c for c in range(en.cycle + 1, en.cycle + 5) if c % 4 == 1)
    assert t1[0].cycle == first_fetch + 3


def test_thread_enable_does_not_restart_running_thread():
    m, tr = run1(prog(lui(1, 0x20000), addi(2, 0, 1), sw(2, 1, 0), addi(3, 0, 5), EBREAK))
    assert m.regs[0][3] == 5 and m.status[0] == HALT_EBREAK
    assert len(tr) == 5


def test_start_pc_is_masked_to_imem():
    # write 0xFFFF_FFFF to START_PC[1]; it reads back as the last IMEM word address
    m, tr = run1(prog(lui(1, 0x20000), li(2, -1), sw(2, 1, 0x14), lw(3, 1, 0x14), EBREAK))
    assert m.regs[0][3] == 0xFFC and m.start_pc[1] == 0xFFC
