"""RV32E (+ minimal Zicsr) decoder for the Metronome ISS.

Rules (see Plan 1 "Core rules"): anything not listed decodes to op == "illegal", including
register numbers >= 16 in any register field the instruction uses, every CSR form other than
`csrrs rd, csr, x0` on cycle/time/mhartid, ecall, and fence.i. `fence` is a NOP.
"""
from dataclasses import dataclass

CSRS = {0xC00: "cycle", 0xC01: "time", 0xF14: "mhartid"}

LOADS = {0: "lb", 1: "lh", 2: "lw", 4: "lbu", 5: "lhu"}
STORES = {0: "sb", 1: "sh", 2: "sw"}
BRANCHES = {0: "beq", 1: "bne", 4: "blt", 5: "bge", 6: "bltu", 7: "bgeu"}
OPIMM = {0: "addi", 2: "slti", 3: "sltiu", 4: "xori", 6: "ori", 7: "andi"}
OP = {(0x00, 0): "add", (0x20, 0): "sub", (0x00, 1): "sll", (0x00, 2): "slt",
      (0x00, 3): "sltu", (0x00, 4): "xor", (0x00, 5): "srl", (0x20, 5): "sra",
      (0x00, 6): "or", (0x00, 7): "and"}


@dataclass(frozen=True)
class Insn:
    op: str
    rd: int = 0
    rs1: int = 0
    rs2: int = 0
    imm: int = 0      # sign-extended Python int (or shamt, or CSR number for csrrs)


ILLEGAL = Insn("illegal")


def _sext(v: int, bits: int) -> int:
    return v - (1 << bits) if v & (1 << (bits - 1)) else v


def decode(w: int) -> Insn:
    w &= 0xFFFF_FFFF
    opc = w & 0x7F
    rd = (w >> 7) & 0x1F
    f3 = (w >> 12) & 7
    rs1 = (w >> 15) & 0x1F
    rs2 = (w >> 20) & 0x1F
    f7 = w >> 25
    imm_i = _sext(w >> 20, 12)
    imm_s = _sext((f7 << 5) | rd, 12)
    imm_b = _sext((((w >> 31) & 1) << 12) | (((w >> 7) & 1) << 11)
                  | (((w >> 25) & 0x3F) << 5) | (((w >> 8) & 0xF) << 1), 13)
    imm_u = _sext(w & 0xFFFF_F000, 32)
    imm_j = _sext((((w >> 31) & 1) << 20) | (((w >> 12) & 0xFF) << 12)
                  | (((w >> 20) & 1) << 11) | (((w >> 21) & 0x3FF) << 1), 21)

    def regs_ok(*rs):
        return all(r < 16 for r in rs)

    if opc == 0x37 and regs_ok(rd):
        return Insn("lui", rd=rd, imm=imm_u)
    if opc == 0x17 and regs_ok(rd):
        return Insn("auipc", rd=rd, imm=imm_u)
    if opc == 0x6F and regs_ok(rd):
        return Insn("jal", rd=rd, imm=imm_j)
    if opc == 0x67 and f3 == 0 and regs_ok(rd, rs1):
        return Insn("jalr", rd=rd, rs1=rs1, imm=imm_i)
    if opc == 0x63 and f3 in BRANCHES and regs_ok(rs1, rs2):
        return Insn(BRANCHES[f3], rs1=rs1, rs2=rs2, imm=imm_b)
    if opc == 0x03 and f3 in LOADS and regs_ok(rd, rs1):
        return Insn(LOADS[f3], rd=rd, rs1=rs1, imm=imm_i)
    if opc == 0x23 and f3 in STORES and regs_ok(rs1, rs2):
        return Insn(STORES[f3], rs1=rs1, rs2=rs2, imm=imm_s)
    if opc == 0x13 and regs_ok(rd, rs1):
        if f3 in OPIMM:
            return Insn(OPIMM[f3], rd=rd, rs1=rs1, imm=imm_i)
        if f3 == 1 and f7 == 0x00:
            return Insn("slli", rd=rd, rs1=rs1, imm=rs2)
        if f3 == 5 and f7 == 0x00:
            return Insn("srli", rd=rd, rs1=rs1, imm=rs2)
        if f3 == 5 and f7 == 0x20:
            return Insn("srai", rd=rd, rs1=rs1, imm=rs2)
        return ILLEGAL
    if opc == 0x33 and (f7, f3) in OP and regs_ok(rd, rs1, rs2):
        return Insn(OP[(f7, f3)], rd=rd, rs1=rs1, rs2=rs2)
    if opc == 0x0F and f3 == 0:
        return Insn("fence")
    if opc == 0x73:
        if w == 0x0010_0073:
            return Insn("ebreak")
        csr = w >> 20
        if f3 == 2 and rs1 == 0 and csr in CSRS and regs_ok(rd):
            return Insn("csrrs", rd=rd, imm=csr)
    return ILLEGAL
