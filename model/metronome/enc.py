"""Tiny RV32E instruction encoders, used by tests and the random program generator.

Not an assembler: each function returns one 32-bit instruction word.
Register arguments are integers 0..15 (x0..x15); immediates are plain Python ints.
"""

M32 = 0xFFFF_FFFF


def _r(f7, rs2, rs1, f3, rd, op):
    return (f7 << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | op


def _i(imm, rs1, f3, rd, op):
    return ((imm & 0xFFF) << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | op


def _s(imm, rs2, rs1, f3, op):
    imm &= 0xFFF
    return ((imm >> 5) << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12) | ((imm & 0x1F) << 7) | op


def _b(imm, rs2, rs1, f3):
    imm &= 0x1FFF
    return (((imm >> 12) & 1) << 31) | (((imm >> 5) & 0x3F) << 25) | (rs2 << 20) | (rs1 << 15) \
        | (f3 << 12) | (((imm >> 1) & 0xF) << 8) | (((imm >> 11) & 1) << 7) | 0x63


def _u(imm20, rd, op):
    return ((imm20 & 0xFFFFF) << 12) | (rd << 7) | op


def _j(imm, rd):
    imm &= 0x1FFFFF
    return (((imm >> 20) & 1) << 31) | (((imm >> 1) & 0x3FF) << 21) | (((imm >> 11) & 1) << 20) \
        | (((imm >> 12) & 0xFF) << 12) | (rd << 7) | 0x6F


# U / J
def lui(rd, imm20): return _u(imm20, rd, 0x37)
def auipc(rd, imm20): return _u(imm20, rd, 0x17)
def jal(rd, off): return _j(off, rd)
def jalr(rd, rs1, imm=0): return _i(imm, rs1, 0, rd, 0x67)

# Branches (offset in bytes, relative to the branch)
def beq(rs1, rs2, off): return _b(off, rs2, rs1, 0)
def bne(rs1, rs2, off): return _b(off, rs2, rs1, 1)
def blt(rs1, rs2, off): return _b(off, rs2, rs1, 4)
def bge(rs1, rs2, off): return _b(off, rs2, rs1, 5)
def bltu(rs1, rs2, off): return _b(off, rs2, rs1, 6)
def bgeu(rs1, rs2, off): return _b(off, rs2, rs1, 7)

# Loads / stores
def lb(rd, rs1, imm=0): return _i(imm, rs1, 0, rd, 0x03)
def lh(rd, rs1, imm=0): return _i(imm, rs1, 1, rd, 0x03)
def lw(rd, rs1, imm=0): return _i(imm, rs1, 2, rd, 0x03)
def lbu(rd, rs1, imm=0): return _i(imm, rs1, 4, rd, 0x03)
def lhu(rd, rs1, imm=0): return _i(imm, rs1, 5, rd, 0x03)
def sb(rs2, rs1, imm=0): return _s(imm, rs2, rs1, 0, 0x23)
def sh(rs2, rs1, imm=0): return _s(imm, rs2, rs1, 1, 0x23)
def sw(rs2, rs1, imm=0): return _s(imm, rs2, rs1, 2, 0x23)

# ALU immediate
def addi(rd, rs1, imm): return _i(imm, rs1, 0, rd, 0x13)
def slti(rd, rs1, imm): return _i(imm, rs1, 2, rd, 0x13)
def sltiu(rd, rs1, imm): return _i(imm, rs1, 3, rd, 0x13)
def xori(rd, rs1, imm): return _i(imm, rs1, 4, rd, 0x13)
def ori(rd, rs1, imm): return _i(imm, rs1, 6, rd, 0x13)
def andi(rd, rs1, imm): return _i(imm, rs1, 7, rd, 0x13)
def slli(rd, rs1, sh): return _r(0x00, sh & 31, rs1, 1, rd, 0x13)
def srli(rd, rs1, sh): return _r(0x00, sh & 31, rs1, 5, rd, 0x13)
def srai(rd, rs1, sh): return _r(0x20, sh & 31, rs1, 5, rd, 0x13)

# ALU register
def add(rd, rs1, rs2): return _r(0x00, rs2, rs1, 0, rd, 0x33)
def sub(rd, rs1, rs2): return _r(0x20, rs2, rs1, 0, rd, 0x33)
def sll(rd, rs1, rs2): return _r(0x00, rs2, rs1, 1, rd, 0x33)
def slt(rd, rs1, rs2): return _r(0x00, rs2, rs1, 2, rd, 0x33)
def sltu(rd, rs1, rs2): return _r(0x00, rs2, rs1, 3, rd, 0x33)
def xor(rd, rs1, rs2): return _r(0x00, rs2, rs1, 4, rd, 0x33)
def srl(rd, rs1, rs2): return _r(0x00, rs2, rs1, 5, rd, 0x33)
def sra(rd, rs1, rs2): return _r(0x20, rs2, rs1, 5, rd, 0x33)
def or_(rd, rs1, rs2): return _r(0x00, rs2, rs1, 6, rd, 0x33)
def and_(rd, rs1, rs2): return _r(0x00, rs2, rs1, 7, rd, 0x33)

# System
def csrr(rd, csr): return _i(csr, 0, 2, rd, 0x73)          # csrrs rd, csr, x0
def csrrs(rd, csr, rs1): return _i(csr, rs1, 2, rd, 0x73)
def csrrw(rd, csr, rs1): return _i(csr, rs1, 1, rd, 0x73)
EBREAK = 0x0010_0073
ECALL = 0x0000_0073
FENCE = 0x0FF0_000F
NOP = 0x0000_0013  # addi x0, x0, 0

CSR_CYCLE, CSR_TIME, CSR_MHARTID = 0xC00, 0xC01, 0xF14


def li(rd, value):
    """Load a 32-bit constant: returns a list of 1 or 2 instruction words (lui+addi)."""
    value &= M32
    lo = value & 0xFFF
    if lo & 0x800:
        lo -= 0x1000
    hi = ((value - lo) >> 12) & 0xFFFFF
    if hi == 0:
        return [addi(rd, 0, lo)]
    return [lui(rd, hi)] + ([addi(rd, rd, lo)] if lo else [])
