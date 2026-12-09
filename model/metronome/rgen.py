"""Constrained-random RV32E program generator for lockstep testing.

gen_program(seed, n) returns a Program: IMEM words plus per-thread start PCs. Each of the four
threads gets its own code region (256 words) with:
  - a prologue setting x1..x15 to random values and the reserved base registers,
  - n random instructions (ALU, shifts, compares, LUI/AUIPC, loads/stores into a DMEM window
    shared by all threads, forward branches and jumps, JALR, small counted loops, CSR reads,
    MMIO reads/writes including short WAIT_UNTILs, and rare faults),
  - an ebreak.
Reserved registers (never a random destination): x11 = MMIO base, x13 = loop counter,
x14 = DMEM window base. rd = x0 is chosen about 10% of the time.
"""
import random
from dataclasses import dataclass, field

from . import enc as E

REGION_WORDS = 256
DMEM_BASE = 0x1000_0000
MMIO_BASE = 0x2000_0000
WINDOW = 256                        # bytes of DMEM the random loads/stores touch
R_MMIO, R_LOOP, R_BASE = 11, 13, 14
FREE = [r for r in range(1, 16) if r not in (R_MMIO, R_LOOP, R_BASE)]


@dataclass
class Program:
    imem: list
    start_pc: list
    mask: int = 0xF
    dmem: list = field(default_factory=list)


class _Gen:
    def __init__(self, rng, n, base_word, max_words=10**9):
        self.r = rng
        self.n = n
        self.max_words = max_words      # word budget for the body (atoms vary in size)
        self.base = base_word
        # "Atoms": ("w", [words]) or a symbolic branch/jump. Branch targets are always the start
        # of an atom, so a jump can never land inside a counted loop or a NOW/WAIT_UNTIL pair.
        self.code = []

    def rd(self):
        return 0 if self.r.random() < 0.10 else self.r.choice(FREE)

    def rs(self):
        return self.r.choice(range(16))

    def emit(self, *w):
        self.code.append(("w", list(w)))

    def imm12(self):
        c = self.r.random()
        if c < 0.3:
            return self.r.choice([0, 1, -1, 2047, -2048, 0x7F, -0x80])
        return self.r.randint(-2048, 2047)

    def alu(self):
        r = self.r
        kind = r.random()
        if kind < 0.45:
            op = r.choice([E.add, E.sub, E.sll, E.slt, E.sltu, E.xor, E.srl, E.sra, E.or_,
                           E.and_])
            self.emit(op(self.rd(), self.rs(), self.rs()))
        elif kind < 0.8:
            op = r.choice([E.addi, E.slti, E.sltiu, E.xori, E.ori, E.andi])
            self.emit(op(self.rd(), self.rs(), self.imm12()))
        elif kind < 0.9:
            op = r.choice([E.slli, E.srli, E.srai])
            self.emit(op(self.rd(), self.rs(), r.randrange(32)))
        else:
            op = r.choice([E.lui, E.auipc])
            self.emit(op(self.rd(), r.getrandbits(20)))

    def mem(self):
        r = self.r
        size = r.choice([1, 2, 4])
        off = r.randrange(0, WINDOW, size)
        if r.random() < 0.01:
            off += r.randrange(1, size) if size > 1 else 0   # rare misaligned access -> fault
        if r.random() < 0.5:
            op = {1: r.choice([E.lb, E.lbu]), 2: r.choice([E.lh, E.lhu]), 4: E.lw}[size]
            self.emit(op(self.rd(), R_BASE, off))
        else:
            op = {1: E.sb, 2: E.sh, 4: E.sw}[size]
            self.emit(op(self.rs(), R_BASE, off))

    def mmio(self):
        r = self.r
        c = r.random()
        if c < 0.3:
            self.emit(E.lw(self.rd(), R_MMIO, r.choice([0x200, 0x108, 0x100, 0x104, 0x000,
                                                         0x010, 0x300])))
        elif c < 0.55:
            self.emit(E.sw(self.rs(), R_MMIO, 0x100))           # GPIO_OUT
        elif c < 0.65:
            self.emit(E.sb(self.rs(), R_MMIO, 0x101))            # byte lane of GPIO_OUT
        elif c < 0.75:
            self.emit(E.sw(self.rs(), R_MMIO, 0x104))            # GPIO_OE
        else:
            # wait a short, random time: t = NOW + k; WAIT_UNTIL = t
            t = r.choice(FREE)
            self.emit(E.lw(t, R_MMIO, 0x200), E.addi(t, t, r.randint(-8, 40)),
                      E.sw(t, R_MMIO, 0x204))

    def csr(self):
        self.emit(E.csrr(self.rd(), self.r.choice([E.CSR_CYCLE, E.CSR_TIME, E.CSR_MHARTID])))

    def branch_or_jump(self, remaining):
        r = self.r
        # forward target: 1..min(8, remaining) instructions ahead (resolved later)
        ahead = r.randint(1, max(1, min(8, remaining)))
        c = r.random()
        if c < 0.75:
            kind = r.choice(["beq", "bne", "blt", "bge", "bltu", "bgeu"])
            self.code.append(("br", kind, self.rs(), self.rs(), ahead))
        elif c < 0.9:
            self.code.append(("jal", self.rd(), ahead))
        else:
            # auipc x12, 0 ; jalr rd, x12, offset   (two words, one atom)
            self.code.append(("jalr", self.rd(), ahead))

    def loop(self):
        r = self.r
        k = r.randint(1, 4)
        saved, self.code = self.code, []
        for _ in range(r.randint(1, 4)):
            self.alu()
        body = [w for _, ws in self.code for w in ws]
        self.code = saved
        back = -4 * (len(body) + 1)
        self.emit(E.addi(R_LOOP, 0, k), *body, E.addi(R_LOOP, R_LOOP, -1),
                  E.bne(R_LOOP, 0, back))

    def body(self):
        r = self.r
        def words():
            return sum(2 if a[0] == "jalr" else len(a[1]) if a[0] == "w" else 1
                       for a in self.code)
        # stop at n atoms, or early if the largest atom (a 7-word loop) might not fit
        while len(self.code) < self.n and words() + 8 <= self.max_words:
            remaining = self.n - len(self.code)   # atoms left
            c = r.random()
            if c < 0.45:
                self.alu()
            elif c < 0.65:
                self.mem()
            elif c < 0.80:
                self.branch_or_jump(remaining)
            elif c < 0.87:
                self.mmio()
            elif c < 0.92:
                self.csr()
            elif c < 0.97:
                self.loop()
            elif c < 0.985:
                self.emit(E.FENCE)
            else:
                # rare: NOPs, or one of the faults (each stops the thread). The GPU coverage
                # run showed the data-access and jump-target faults were never generated.
                self.emit(r.choice([E.NOP, E.NOP, E.NOP,
                                    0x0000_0000,              # illegal instruction
                                    E.lw(self.rd(), 0, 64),   # data access: load from IMEM
                                    E.sw(self.rs(), 0, 8),    # data access: store to IMEM
                                    E.jal(0, 4096),           # jump outside IMEM
                                    E.beq(0, 0, 2),           # taken branch, misaligned target
                                    E.jalr(0, 0, 2)]))        # jalr to a misaligned target

    def resolve(self):
        """Lay out the atoms and turn symbolic branches into words. A branch `ahead` atoms
        forward targets the start of atom i+1+ahead; past the end means the ebreak padding."""
        size = [2 if a[0] == "jalr" else len(a[1]) if a[0] == "w" else 1 for a in self.code]
        pos = [0]
        for n in size:
            pos.append(pos[-1] + n)
        out = []
        for i, a in enumerate(self.code):
            if a[0] == "w":
                out += a[1]
                continue
            tgt = pos[min(i + 1 + a[-1], len(self.code))]
            if a[0] == "br":
                out.append(getattr(E, a[1])(a[2], a[3], 4 * (tgt - pos[i])))
            elif a[0] == "jal":
                out.append(E.jal(a[1], 4 * (tgt - pos[i])))
            else:   # auipc x12 at pos[i]; target relative to it
                out += [E.auipc(12, 0), E.jalr(a[1], 12, 4 * (tgt - pos[i]))]
        return out


def gen_program(seed: int, n: int = 120) -> Program:
    rng = random.Random(seed)
    imem = []
    starts = []
    for h in range(4):
        base = h * REGION_WORDS
        starts.append(base * 4)
        words = []
        for r in range(1, 16):
            words += E.li(r, rng.getrandbits(32))
        words += E.li(R_MMIO, MMIO_BASE) + E.li(R_BASE, DMEM_BASE)
        g = _Gen(rng, n, base + len(words), max_words=REGION_WORDS - len(words) - 10)
        g.body()
        words += g.resolve()
        words += [E.EBREAK] * 10           # forward jumps past the end land here
        if len(words) > REGION_WORDS:
            raise ValueError(f"thread {h} program too long ({len(words)} words); lower n")
        imem += words + [0] * (REGION_WORDS - len(words))
    dmem = [rng.getrandbits(32) for _ in range(WINDOW // 4)]
    return Program(imem=imem, start_pc=starts, mask=0xF, dmem=dmem)
