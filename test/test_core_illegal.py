"""Illegal and near-illegal instruction encodings, RTL in lockstep with the ISS (mutation
testing, Plan 2 Task 10, found that most decoder "illegal" conditions were never exercised).

1. test_illegal_encodings: a directed list built per instruction class: RV32E register numbers
   x16..x31 in every register field of every format, funct3 values a class does not define,
   funct7 values OP / shift immediates do not define, every opcode the core does not
   implement (32-bit and compressed), unknown CSRs and CSR writes. Every one must trap with
   ERR_ILLEGAL in the RTL and the ISS, on the same cycle (lockstep), with nothing written.
2. test_random_encodings: random 32-bit words whose opcode is one the core implements, so
   most fields are random; legal ones execute, illegal ones trap. Only lockstep is checked.
Four encodings run at once, one per thread; each is followed by EBREAK.
3. test_blocked_stores_write_nothing, test_store_at_every_pc_near_the_end: stores that must not
   reach DMEM (illegal encodings and misaligned addresses in DMEM; a store in the last IMEM word, whose
   pc + 4 is outside IMEM), and legal stores whose PC differs from the last word in one bit.
   Found missing by the second mt_core mutation campaign (2026-12-22).
"""
import os
import random
import sys

import cocotb

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "model"))
sys.path.insert(0, HERE)

from lockstep import run_lockstep  # noqa: E402
from metronome.enc import EBREAK, addi, bne, jal, lui, lw, sw  # noqa: E402
from metronome.iss import ERR_ACCESS, ERR_ILLEGAL, ERR_MISALIGNED, HALT_EBREAK  # noqa: E402

LUI, AUIPC, JAL, JALR, BRANCH, LOAD, STORE, OPIMM, OP, SYSTEM, FENCE = (
    0x37, 0x17, 0x6F, 0x67, 0x63, 0x03, 0x23, 0x13, 0x33, 0x73, 0x0F)
IMPLEMENTED = {LUI, AUIPC, JAL, JALR, BRANCH, LOAD, STORE, OPIMM, OP, SYSTEM, FENCE}


def r(f7, rs2, rs1, f3, rd, op):
    return (f7 << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | op


def i(imm, rs1, f3, rd, op):
    return ((imm & 0xFFF) << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | op


def illegal_encodings():
    out = []
    hi = (16, 21, 31)                               # register numbers RV32E does not have
    for rd in hi:
        out += [(1 << 12) | (rd << 7) | LUI, (1 << 12) | (rd << 7) | AUIPC,
                (8 << 21) | (rd << 7) | JAL, i(0, 0, 0, rd, JALR)]
        out += [i(0, 0, f3, rd, LOAD) for f3 in (0, 1, 2, 4, 5)]
        out += [i(1, 0, f3, rd, OPIMM) for f3 in (0, 2, 3, 4, 6, 7)]
        out += [r(0, 1, 0, 1, rd, OPIMM), r(0, 1, 0, 5, rd, OPIMM), r(0x20, 1, 0, 5, rd, OPIMM)]
        out += [r(0, 0, 0, f3, rd, OP) for f3 in range(8)] + [r(0x20, 0, 0, 0, rd, OP),
                                                               r(0x20, 0, 0, 5, rd, OP)]
        out += [i(0xC00, 0, 2, rd, SYSTEM)]         # csrr rd>=16, cycle
    for rs1 in hi:
        out += [i(0, rs1, 0, 1, JALR)]
        out += [r(0, 0, rs1, f3, 0, BRANCH) | (4 << 8) for f3 in (0, 1, 4, 5, 6, 7)]
        out += [i(0, rs1, f3, 1, LOAD) for f3 in (0, 1, 2, 4, 5)]
        out += [r(0, 0, rs1, f3, 0, STORE) for f3 in (0, 1, 2)]
        out += [i(1, rs1, f3, 1, OPIMM) for f3 in (0, 2, 3, 4, 6, 7)]
        out += [r(0, 1, rs1, 1, 1, OPIMM), r(0, 1, rs1, 5, 1, OPIMM), r(0x20, 1, rs1, 5, 1, OPIMM)]
        out += [r(0, 0, rs1, f3, 1, OP) for f3 in range(8)]
        out += [i(0xC00, rs1, 2, 1, SYSTEM)]
    for rs2 in hi:
        out += [r(0, rs2, 0, f3, 0, BRANCH) | (4 << 8) for f3 in (0, 1, 4, 5, 6, 7)]
        out += [r(0, rs2, 0, f3, 0, STORE) for f3 in (0, 1, 2)]
        out += [r(0, rs2, 0, f3, 1, OP) for f3 in range(8)]
        out += [r(0x20, rs2, 0, 0, 1, OP), r(0x20, rs2, 0, 5, 1, OP)]
    # funct3 a class does not define
    out += [i(0, 0, f3, 1, JALR) for f3 in range(1, 8)]
    out += [r(0, 0, 0, f3, 0, BRANCH) | (4 << 8) for f3 in (2, 3)]
    out += [i(0, 0, f3, 1, LOAD) for f3 in (3, 6, 7)]
    out += [r(0, 0, 0, f3, 0, STORE) for f3 in range(3, 8)]
    out += [i(0, 0, f3, 0, FENCE) for f3 in range(1, 8)]
    out += [i(0xC00, 0, f3, 1, SYSTEM) for f3 in (1, 3, 4, 5, 6, 7)]
    # funct7 OP and shift immediates do not define
    for f7 in (0x01, 0x02, 0x10, 0x21, 0x40, 0x7F):
        out += [r(f7, 2, 1, f3, 3, OP) for f3 in range(8)]
        out += [r(f7, 3, 1, 1, 3, OPIMM), r(f7, 3, 1, 5, 3, OPIMM)]
    out += [r(0x20, 2, 1, f3, 3, OP) for f3 in (1, 2, 3, 4, 6, 7)]
    out += [r(0x20, 3, 1, 1, 3, OPIMM)]
    # SYSTEM: unknown CSRs, CSR writes, other funct12
    out += [i(csr, 0, 2, 1, SYSTEM) for csr in (0x000, 0x300, 0x301, 0xC02, 0xC80, 0xF11, 0xF15)]
    out += [i(0xC00, 1, 2, 1, SYSTEM), i(0xF14, 2, 2, 1, SYSTEM)]   # csrrs with rs1 != x0
    out += [i(f12, 0, 0, 0, SYSTEM) for f12 in (0x002, 0x102, 0x105, 0x302)]
    out += [i(0x001, 0, 0, 1, SYSTEM), i(0x001, 1, 0, 0, SYSTEM)]  # ebreak with rd/rs1 != 0
    # opcodes the core does not implement; compressed (low bits != 11)
    out += [op for op in range(0x03, 0x80, 4) if op not in IMPLEMENTED]
    out += [0x0000_0001, 0x0000_0002, 0x0000_4501, 0xFFFF_FFFF, 0x0000_0000]
    return list(dict.fromkeys(out))                 # unique, order kept


async def run_group(dut, words_list):
    """One encoding per thread, each followed by EBREAK."""
    words, starts = [], []
    for w in words_list:
        starts.append(4 * len(words))
        words += [w, EBREAK]
    mask = (1 << len(words_list)) - 1
    starts += [0] * (4 - len(starts))
    trace, m = await run_lockstep(dut, words, start_mask=mask, start_pc=starts,
                                  max_cycles=4000)
    return trace, m


@cocotb.test()
async def test_illegal_encodings(dut):
    enc = illegal_encodings()
    assert len(enc) > 300
    bad = []
    for k in range(0, len(enc), 4):
        group = enc[k:k + 4]
        trace, m = await run_group(dut, group)
        for h, w in enumerate(group):
            if m.status[h] != ERR_ILLEGAL:
                bad.append((hex(w), m.status[h]))
        assert not any(t.rd and not t.trap for t in trace if t.insn in group), group
    assert not bad, f"encodings that did not trap as illegal: {bad}"


@cocotb.test()
async def test_random_encodings(dut):
    rng = random.Random(int(os.environ.get("ILLEGAL_SEED", "1")))
    ops = sorted(IMPLEMENTED)
    words = []
    for _ in range(int(os.environ.get("ILLEGAL_COUNT", "400"))):
        w = rng.getrandbits(32)
        words.append((w & ~0x7F) | rng.choice(ops))
    for k in range(0, len(words), 4):
        await run_group(dut, words[k:k + 4])


OLD = [0xC0DE_0000 | k * 0x0101 for k in range(16)]      # DMEM before the run


def reader(n):
    """Thread 0: wait until the other threads have stored, then load DMEM words 0..n-1 (lockstep
    compares every loaded value, so a store that went wrong shows here)."""
    return ([addi(4, 0, 60), addi(4, 4, -1), bne(4, 0, -4), lui(8, 0x10000)] +
            [lw(5, 8, 4 * k) for k in range(n)] + [EBREAK])


@cocotb.test()
async def test_blocked_stores_write_nothing(dut):
    # base x8 = DMEM, data x5; rs1 = x24 / rs2 = x21 are x8 / x5 with the RV32E-illegal bit set
    bad = [r(0, 5, 8, f3, 0, STORE) for f3 in range(3, 8)]
    bad += [r(0, 21, 8, f3, 0, STORE) for f3 in (0, 1, 2)]
    bad += [r(0, 5, 24, f3, 0, STORE) for f3 in (0, 1, 2)]
    bad = [(w, ERR_ILLEGAL) for w in bad]
    # sh at byte offsets 1 and 3, sw at 1, 2 and 3 (S-type: the low offset bits sit in rd's place)
    bad += [(r(0, 5, 8, f3, off, STORE), ERR_MISALIGNED)
            for f3, off in ((1, 1), (1, 3), (2, 1), (2, 2), (2, 3))]
    last = sw(5, 8, 0)
    for k in range(0, len(bad), 2):
        imem = [0] * 1024
        rd = reader(4)
        imem[0:len(rd)] = rd
        pair = (bad + bad[:1])[k:k + 2]
        for t, (w, _) in enumerate(pair):                 # threads 1, 2: a store that must trap
            imem[100 + 50 * t:104 + 50 * t] = [lui(8, 0x10000), addi(5, 0, 0x155), w, EBREAK]
        imem[1021:1024] = [lui(8, 0x10000), addi(5, 0, 0x2AA), last]       # thread 3: last word
        _, m = await run_lockstep(dut, imem, OLD, start_mask=0xF,
                                  start_pc=(0, 400, 600, 4 * 1021), max_cycles=3000)
        assert m.status == [HALT_EBREAK, pair[0][1], pair[1][1], ERR_ACCESS], m.status
        assert m.regs[0][5] == OLD[3]


@cocotb.test()
async def test_store_at_every_pc_near_the_end(dut):
    """Legal stores at the ten word addresses that differ from the last one (1023) in one bit."""
    at = [1023 ^ (1 << b) for b in range(9, -1, -1)]      # 511, 767, ..., 1021, 1022
    imem = [0] * 1024
    rd = reader(10)
    imem[0:len(rd)] = rd
    pro = [lui(8, 0x10000), addi(5, 0, 0x100)]
    imem[100:103] = pro + [jal(0, 4 * (at[0] - 102))]
    for k, a in enumerate(at):
        imem[a] = sw(8, 8, 4 * k)                         # the base address itself as data
        nxt = at[k + 1] if k + 1 < len(at) else 104       # 104: EBREAK
        if nxt != a + 1:
            imem[a + 1] = jal(0, 4 * (nxt - a - 1))
    imem[104] = EBREAK
    _, m = await run_lockstep(dut, imem, OLD, start_mask=3, start_pc=(0, 400, 0, 0),
                              max_cycles=3000)
    assert m.status[:2] == [HALT_EBREAK, HALT_EBREAK], m.status
    assert m.regs[0][5] == 0x1000_0000
