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

gen_program(seed, n, ports=True) adds timed-port atoms (model/metronome/ports.py). Thread h only
touches port h (base in the reserved register x15), so threads never reconfigure each other's
port. Every port atom is self-contained (branches only land on atom starts) and bounded:
  - the prologue configures the port (always enabled from then on); in half the programs the
    threads get disjoint output/clock pins, so every port's waveform reaches the pads;
  - configure: idle-wait (STATUS busy == 0 and TX level == 0) first, because PERIOD/WIDTH/CFG
    must not change mid-transfer; then PERIOD 2..40, WIDTH 1..32 and a random enabled CFG;
  - transfer: optional START_AT (NOW - 20 .. NOW + 60), push 1..6 words; if CFG's in pin is not
    31 (checked at run time) pop exactly the words kept: k <= 4 pops right away (blocking),
    k > 4 idle-waits first and pops 4 (the rest overflowed). So the RX FIFO is empty again at
    the end of every atom;
  - OUT_VAL / OUT_AT at NOW - 40 .. NOW + 60 (past ones set LATE), STATUS reads and W1C writes;
  - WAIT (condition 0..3, timeout 1..8 periods, never none) followed by EVENT_TIME;
  - CRC_CFG / CRC_POLY / CRC_VALUE writes and reads; plain register reads;
  - Plan 3 Task 1: WAIT with start on event (WAIT[2]): idle-wait, WAIT, 1..3 words queued
    behind the hold, EVENT_TIME, release with START_AT if it timed out, then the pops as in a
    transfer; STATUS read while armed (STATUS[10]); GPIO set/clear alias writes (the other
    threads' GPIO writes race with them, as the plain GPIO writes already do).
Programs with ports=True also carry `inputs` ({cycle: gpio_in}, changing bits 7..19) for the
lockstep test. ports=False draws exactly the same random numbers as before (the GPU model
model/metronome/gpu_iss.py and model/gpu_fuzz.py rely on that and do not model ports).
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
# timed ports (ports=True only)
R_PORT = 15                         # this thread's port base (port h for thread h)
FREE_PORTS = [r for r in FREE if r != R_PORT]
PORT_BASE = 0x2000_1000
NOW_OFF = 0x200                     # NOW, relative to R_MMIO
(P_CFG, P_PERIOD, P_WIDTH, P_TX, P_RX, P_STATUS, P_START_AT, P_OUT_VAL, P_OUT_AT, P_WAIT,
 P_EVENT_TIME) = (0x00, 0x04, 0x08, 0x0C, 0x10, 0x14, 0x18, 0x1C, 0x20, 0x24, 0x28)
P_CRC_POLY, P_CRC_VALUE, P_CRC_CFG = 0x40, 0x44, 0x48
PORT_ATOM_MAX = 48                  # words of the largest port atom (budget margin)


@dataclass
class Program:
    imem: list
    start_pc: list
    mask: int = 0xF
    dmem: list = field(default_factory=list)
    inputs: dict = None             # {cycle: gpio_in} for the lockstep (ports=True only)


class _Gen:
    def __init__(self, rng, n, base_word, max_words=10**9, ports=False):
        self.r = rng
        self.ports = ports
        self.free = FREE_PORTS if ports else FREE
        self.margin = PORT_ATOM_MAX if ports else 8
        self.pins = None                # ports: output pins this thread may claim (None = any)
        self.n = n
        self.max_words = max_words      # word budget for the body (atoms vary in size)
        self.base = base_word
        # "Atoms": ("w", [words]) or a symbolic branch/jump. Branch targets are always the start
        # of an atom, so a jump can never land inside a counted loop or a NOW/WAIT_UNTIL pair.
        self.code = []

    def rd(self):
        return 0 if self.r.random() < 0.10 else self.r.choice(self.free)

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
            t = r.choice(self.free)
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
        while len(self.code) < self.n and words() + self.margin <= self.max_words:
            remaining = self.n - len(self.code)   # atoms left
            if self.ports and r.random() < 0.3:
                self.port_atom()
                continue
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

    # ---- timed ports (ports=True) ----------------------------------------------------------
    def tmp(self, *avoid):
        return self.r.choice([x for x in self.free if x not in avoid])

    @staticmethod
    def st(t, off, value):
        """t = value; port[off] = t"""
        return E.li(t, value) + [E.sw(t, R_PORT, off)]

    @staticmethod
    def idle_wait(t):
        """Spin until STATUS busy == 0 and TX level == 0 (every transfer finishes)."""
        return [E.lw(t, R_PORT, P_STATUS), E.andi(t, t, 0x47), E.bne(t, 0, -8)]

    def now_plus(self, t, lo, hi):
        return [E.lw(t, R_MMIO, NOW_OFF), E.addi(t, t, self.r.randint(lo, hi))]

    def rand_cfg(self):
        r = self.r
        outs = self.pins if self.pins else list(range(15))
        out = r.choice(outs + [31])
        if r.random() < 0.3:
            inp = out                                  # loopback (uo_out pins read back)
        else:
            inp = r.choice(list(range(20)) + [31])
        clk = r.choice(outs + [31])
        v = (out | inp << 5 | clk << 10 | r.getrandbits(1) << 15 | r.getrandbits(1) << 16 |
             r.getrandbits(1) << 17 | r.getrandbits(1) << 18 | r.getrandbits(1) << 19 |
             r.getrandbits(1) << 20 | 1 << 31)
        if r.random() < 0.15:
            v |= (r.getrandbits(10) << 21) & ~(3 << 21)   # undefined bits (not EXTCLK, FRAME)
        return v & ~(1 << 30)          # bit 30 = SNIFF (edge capture; rgen_ports.py covers it)

    def rand_period(self):
        r = self.r
        p = r.randint(2, 6) if r.random() < 0.4 else r.randint(2, 40)
        c = r.random()
        if c < 0.05:
            return r.choice([0, 1])                     # clamped to 2
        if c < 0.12:
            return p | r.getrandbits(16) << 16          # upper half ignored
        return p

    def rand_width(self):
        r = self.r
        w = r.randint(1, 8) if r.random() < 0.4 else r.randint(1, 32)
        c = r.random()
        if c < 0.05:
            return r.choice([0, 33, 50, 63])           # clamped to 1 / 32
        if c < 0.10:
            return w | 64                               # bit 6 and up ignored
        return w

    def port_config_words(self, t):
        regs = [(P_PERIOD, self.rand_period()), (P_WIDTH, self.rand_width()),
                (P_CFG, self.rand_cfg())]
        self.r.shuffle(regs)
        out = []
        for off, v in regs:
            out += self.st(t, off, v)
        return out

    def port_configure(self):
        r = self.r
        t = self.tmp()
        w = self.idle_wait(t)
        if r.random() < 0.8:
            w += self.port_config_words(t)
        else:                                           # change only one register
            off, v = r.choice([(P_PERIOD, self.rand_period()), (P_WIDTH, self.rand_width()),
                               (P_CFG, self.rand_cfg())])
            w += self.st(t, off, v)
        if r.random() < 0.3:
            w.append(E.lw(self.rd(), R_PORT, r.choice([P_CFG, P_PERIOD, P_WIDTH])))
        self.emit(*w)

    def port_transfer(self):
        r = self.r
        t = self.tmp()
        w = []
        if r.random() < 0.2:
            w += self.idle_wait(t)
        if r.random() < 0.3:
            w += self.now_plus(t, -20, 60) + [E.sw(t, R_PORT, P_START_AT)]
        k = r.randint(1, 4) if r.random() < 0.85 else r.randint(5, 6)
        for _ in range(k):
            w += self.st(t, P_TX, r.getrandbits(32))
        # pop the received words only if CFG's in pin is not 31 (checked at run time)
        u = self.tmp(t)
        pops = []
        if k > 4:
            pops += self.idle_wait(t)                   # all k done: 4 kept, rest overflowed
        pops += [E.lw(self.rd(), R_PORT, P_RX) for _ in range(min(k, 4))]
        if r.random() < 0.3:
            pops.append(E.lw(self.rd(), R_PORT, P_STATUS))
        w += [E.lw(t, R_PORT, P_CFG), E.srli(t, t, 5), E.andi(t, t, 31), E.addi(u, 0, 31),
              E.beq(t, u, 4 * (len(pops) + 1))] + pops
        if r.random() < 0.2:
            w += self.idle_wait(t)
        self.emit(*w)

    def port_out_at(self):
        r = self.r
        t = self.tmp()
        w = []
        for _ in range(r.choice([1, 1, 1, 2])):         # a second one blocks while pending
            if r.random() < 0.7:
                w += self.st(t, P_OUT_VAL, r.choice([0, 1, r.getrandbits(32)]))
            w += self.now_plus(t, -40, 60) + [E.sw(t, R_PORT, P_OUT_AT)]
        if r.random() < 0.3:
            w.append(E.lw(self.rd(), R_PORT, r.choice([P_OUT_VAL, P_STATUS])))
        self.emit(*w)

    def port_status(self):
        r = self.r
        if r.random() < 0.5:
            self.emit(E.lw(self.rd(), R_PORT, P_STATUS))
        else:
            v = r.choice([0x80, 0x100, 0x200, 0x380, r.getrandbits(32)])
            self.emit(*self.st(self.tmp(), P_STATUS, v))

    def port_wait(self):
        r = self.r
        t = self.tmp()
        to = r.randint(1, 8)
        w = self.st(t, P_WAIT, r.randint(0, 3) | to << 16)
        w.append(E.lw(self.rd(), R_PORT, P_EVENT_TIME))
        if r.random() < 0.5:
            w.append(E.lw(self.rd(), R_PORT, P_STATUS))
        self.emit(*w)

    def port_wait_start(self):
        r = self.r
        t = self.tmp()
        u = self.tmp(t)
        w = self.idle_wait(t)                           # FIFO empty: the held words fit
        w += self.st(t, P_WAIT, r.randint(0, 3) | 4 | r.randint(1, 8) << 16)
        if r.random() < 0.4:
            w.append(E.lw(self.rd(), R_PORT, P_STATUS))   # STATUS[10] = armed
        k = r.randint(1, 3)
        for _ in range(k):
            w += self.st(t, P_TX, r.getrandbits(32))
        w.append(E.lw(self.rd(), R_PORT, P_EVENT_TIME))
        # timed out: the hold stays, release it with START_AT
        rel = self.now_plus(t, -20, 60) + [E.sw(t, R_PORT, P_START_AT)]
        w += [E.lw(t, R_PORT, P_STATUS), E.andi(t, t, 0x100), E.beq(t, 0, 4 * (len(rel) + 1))]
        w += rel
        pops = [E.lw(self.rd(), R_PORT, P_RX) for _ in range(k)]
        w += [E.lw(t, R_PORT, P_CFG), E.srli(t, t, 5), E.andi(t, t, 31), E.addi(u, 0, 31),
              E.beq(t, u, 4 * (len(pops) + 1))] + pops
        self.emit(*w)

    def gpio_alias(self):
        r = self.r
        off = r.choice([0x110, 0x114, 0x118, 0x11C])
        st = r.choice([E.sw, E.sw, E.sb, E.sh])
        if st is E.sb:
            off += r.randrange(4)
        elif st is E.sh:
            off += 2 * r.randrange(2)
        self.emit(st(self.rs(), R_MMIO, off))

    def port_crc(self):
        r = self.r
        t = self.tmp()
        w = []
        for _ in range(r.randint(1, 3)):
            c = r.random()
            if c < 0.3:
                v = r.randint(0, 31) | r.getrandbits(1) << 5 | r.choice([0, 1, 2]) << 7
                w += self.st(t, P_CRC_CFG, v)
            elif c < 0.5:
                w += self.st(t, P_CRC_POLY, r.getrandbits(32))
            elif c < 0.7:
                w += self.st(t, P_CRC_VALUE, r.getrandbits(32))
            else:
                w.append(E.lw(self.rd(), R_PORT, r.choice([P_CRC_POLY, P_CRC_VALUE, P_CRC_CFG])))
        self.emit(*w)

    def port_read(self):
        off = self.r.choice([P_CFG, P_PERIOD, P_WIDTH, P_STATUS, P_OUT_VAL, P_EVENT_TIME,
                             P_CRC_POLY, P_CRC_VALUE, P_CRC_CFG])
        self.emit(E.lw(self.rd(), R_PORT, off))

    def port_atom(self):
        c = self.r.random()
        if c < 0.12:
            self.port_configure()
        elif c < 0.45:
            self.port_transfer()
        elif c < 0.58:
            self.port_out_at()
        elif c < 0.68:
            self.port_status()
        elif c < 0.76:
            self.port_wait()
        elif c < 0.82:
            self.port_wait_start()
        elif c < 0.86:
            self.gpio_alias()
        elif c < 0.94:
            self.port_crc()
        else:
            self.port_read()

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


def gen_inputs(seed: int, cycles: int = 400_000) -> dict:
    """Changing levels on gpio_in bits 7..19 (the pins ports read from outside), from a
    separate random stream: bursts of fast toggles and long quiet stretches."""
    rng = random.Random(seed * 7919 + 0x1D)
    out, t = {}, 0
    while t < cycles:
        out[t] = rng.getrandbits(13) << 7
        t += rng.randint(1, 6) if rng.random() < 0.3 else rng.randint(7, 300)
    return out


def gen_program(seed: int, n: int = 120, ports: bool = False) -> Program:
    rng = random.Random(seed)
    imem = []
    starts = []
    pins = [None] * 4
    if ports and rng.random() < 0.5:
        # disjoint output pins per thread, so ports 1..3 are never hidden on the pads by a
        # lower port claiming the same pin (the pin mux lets the lowest port number win)
        perm = rng.sample(range(15), 15)
        pins = [perm[3 * h:3 * h + 3] for h in range(4)]
        for extra, h in zip(perm[12:], rng.sample(range(4), 3)):
            pins[h].append(extra)
    for h in range(4):
        base = h * REGION_WORDS
        starts.append(base * 4)
        words = []
        for r in range(1, 16):
            words += E.li(r, rng.getrandbits(32))
        words += E.li(R_MMIO, MMIO_BASE) + E.li(R_BASE, DMEM_BASE)
        if ports:
            g = _Gen(rng, n, 0, ports=True)
            g.pins = pins[h]
            words += E.li(R_PORT, PORT_BASE + 0x100 * h) + g.port_config_words(g.tmp())
        g = _Gen(rng, n, base + len(words), max_words=REGION_WORDS - len(words) - 10,
                 ports=ports)
        g.pins = pins[h]
        g.body()
        words += g.resolve()
        words += [E.EBREAK] * 10           # forward jumps past the end land here
        if len(words) > REGION_WORDS:
            raise ValueError(f"thread {h} program too long ({len(words)} words); lower n")
        imem += words + [0] * (REGION_WORDS - len(words))
    dmem = [rng.getrandbits(32) for _ in range(WINDOW // 4)]
    return Program(imem=imem, start_pc=starts, mask=0xF, dmem=dmem,
                   inputs=gen_inputs(seed) if ports else None)
