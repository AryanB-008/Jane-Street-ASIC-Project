"""Cycle-accurate instruction-set simulator for Metronome (the golden reference model).

Timing model (must match the RTL exactly; see Plan 1 "Core rules"):
- One clock = one `step()`. `cycle` counts clocks since reset; `now` is the NOW counter
  (also incremented every clock, but settable by tests to exercise wrap-around).
- Slot schedule: thread h may fetch in cycles where cycle % 4 == h. It fetches only if its
  status is RUNNING and it has no instruction in flight. The instruction takes effect in its
  W cycle = fetch cycle + 3, and the Retire record carries that cycle.
- Everything architectural (register write, memory write, MMIO, status change, the value of
  `now` seen by NOW/CSRs/WAIT_UNTIL) happens in the W cycle. A state change made in cycle c is
  visible to fetch decisions from cycle c+1 on.
- Blocking MMIO not ready -> no effect, no Retire, PC unchanged; the thread re-fetches the same
  PC in its next slot ("replay").
- A faulting instruction (illegal, misaligned, access error) commits nothing: PC stays on it,
  the thread's status becomes the error code, and a Retire with trap=1 is emitted.
- ebreak retires normally (trap=0), PC stays on the ebreak, status becomes HALT_EBREAK.
"""
from dataclasses import dataclass

from .decode import decode
from .ports import Ports, Replay as PortReplay

M32 = 0xFFFF_FFFF

# Status codes (3 bits per thread)
RUNNING, HALTED, HALT_EBREAK, ERR_ILLEGAL, ERR_MISALIGNED, ERR_ACCESS = range(6)

# Memory map
IMEM_BASE = 0x0000_0000
DMEM_BASE = 0x1000_0000
MMIO_BASE = 0x2000_0000
MMIO_SIZE = 0x1_0000
THREAD_ENABLE = 0x2000_0000
START_PC0 = 0x2000_0010
GPIO_OUT = 0x2000_0100
GPIO_OE = 0x2000_0104
GPIO_IN = 0x2000_0108
# Write-1-to-set / write-1-to-clear aliases of GPIO_OUT and GPIO_OE (Plan 3 Task 1): bits
# written as 1 are set (cleared), the others keep their value, so threads can share the GPIO
# registers without read-modify-write races. Applied at the end of the cycle like every write;
# a sub-word store only touches the bytes it writes. Write-only (read as 0).
GPIO_OUT_SET = 0x2000_0110
GPIO_OUT_CLR = 0x2000_0114
GPIO_OE_SET = 0x2000_0118
GPIO_OE_CLR = 0x2000_011C
NOW = 0x2000_0200
WAIT_UNTIL = 0x2000_0204

GPIO_BITS = 0xF_FFFF   # 20 pins
OE_BITS = 0xFF         # uio[7:0]
NTHREADS = 4


@dataclass
class Retire:
    cycle: int
    hart: int
    pc: int
    insn: int
    rd: int = 0
    rd_wdata: int = 0
    mem_addr: int = 0
    mem_wmask: int = 0
    mem_wdata: int = 0
    trap: int = 0


def _s32(v: int) -> int:
    v &= M32
    return v - (1 << 32) if v & 0x8000_0000 else v


class _Fault(Exception):
    def __init__(self, code):
        self.code = code


class _Replay(Exception):
    pass


class Machine:
    def __init__(self, imem_words: int = 1024, dmem_words: int = 1024):
        self.imem = [0] * imem_words
        self.dmem = [0] * dmem_words
        self.imem_bytes = imem_words * 4
        self.dmem_bytes = dmem_words * 4
        self.reset()

    # ---- setup -------------------------------------------------------------------------
    def reset(self):
        self.cycle = 0
        self.now = 0
        self.regs = [[0] * 16 for _ in range(NTHREADS)]
        self.pc = [0] * NTHREADS
        self.start_pc = [0] * NTHREADS
        self.status = [HALTED] * NTHREADS
        self.gpio_out = 0
        self.gpio_oe = 0
        self.gpio_in = 0
        self._inflight = [None] * NTHREADS   # fetch cycle of the in-flight insn, or None
        self.ports = Ports()
        self.pad_val = 0          # pin-mux outputs (GPIO bits 0..14) in the last stepped cycle
        self.pad_oe = 0           # pin-mux uio output enables in the last stepped cycle
        self.pad_out_val = 0      # the physical pads: pad_val/pad_oe of the previous cycle
        self.pad_out_oe = 0       # (the chip registers the pin mux output, one cycle delay)

    def load_imem(self, words, base: int = 0):
        for i, w in enumerate(words):
            self.imem[base // 4 + i] = w & M32

    def load_dmem(self, words, base: int = 0):
        for i, w in enumerate(words):
            self.dmem[base // 4 + i] = w & M32

    def enable(self, mask: int):
        """Start every thread in `mask` that is not running, at its start_pc (like a
        THREAD_ENABLE write, but taking effect immediately, before the next step)."""
        for h in range(NTHREADS):
            if mask >> h & 1 and self.status[h] != RUNNING:
                self.pc[h] = self.start_pc[h] & self._pc_mask
                self.status[h] = RUNNING

    @property
    def _pc_mask(self):
        """PCs and START_PC hold only an IMEM word address (the RTL stores no more bits)."""
        return (self.imem_bytes - 1) & ~3

    # ---- clocking ----------------------------------------------------------------------
    def step(self):
        """Advance one clock. Returns the list of Retire records produced in this cycle."""
        c = self.cycle
        out = []
        # Pin-mux outputs during this cycle come from the state at its start; the physical
        # pads show what the mux produced in the previous cycle.
        self.pad_out_val, self.pad_out_oe = self.pad_val, self.pad_oe
        self.pad_val, self.pad_oe = self.ports.pads(self.now, self.gpio_out, self.gpio_oe)
        # Fetch decision uses state as of the start of this cycle.
        h = c % NTHREADS
        if self.status[h] == RUNNING and self._inflight[h] is None:
            self._inflight[h] = c
        # W stage: the thread that fetched 3 cycles ago.
        hw = (c - 3) % NTHREADS
        if c >= 3 and self._inflight[hw] == c - 3:
            self._inflight[hw] = None
            r = self._execute(hw)
            if r is not None:
                out.append(r)
        # End of cycle: port writes were applied at commit; now the ports tick.
        self.ports.tick(self.now, self._pin_level)
        self.cycle = c + 1
        self.now = (self.now + 1) & M32
        return out

    def _pin_level(self, i):
        """Synchronized level of GPIO pin i as the ports see it: uo_out pins (0..6) read back
        the pad output, the others come from gpio_in (the synchronized external level)."""
        if i < 7:
            return (self.pad_val >> i) & 1
        return (self.gpio_in >> i) & 1

    def run(self, cycles: int):
        out = []
        for _ in range(cycles):
            out.extend(self.step())
        return out

    def run_until_halted(self, max_cycles: int = 1_000_000):
        out = []
        for _ in range(max_cycles):
            out.extend(self.step())
            if all(s != RUNNING for s in self.status) and all(f is None for f in self._inflight):
                return out
        raise TimeoutError(f"threads still running after {max_cycles} cycles: {self.status}")

    # ---- execution ---------------------------------------------------------------------
    def _execute(self, h: int):
        pc = self.pc[h]
        word = self.imem[(pc - IMEM_BASE) // 4]
        d = decode(word)
        r = Retire(cycle=self.cycle, hart=h, pc=pc, insn=word)
        regs = self.regs[h]
        rs1 = regs[d.rs1]
        rs2 = regs[d.rs2]
        op = d.op
        next_pc = (pc + 4) & M32
        wd = None   # value written to rd, if any
        try:
            if op == "illegal":
                raise _Fault(ERR_ILLEGAL)
            elif op == "lui":
                wd = d.imm & M32
            elif op == "auipc":
                wd = (pc + d.imm) & M32
            elif op == "jal":
                wd = next_pc
                next_pc = (pc + d.imm) & M32
            elif op == "jalr":
                wd = next_pc
                next_pc = (rs1 + d.imm) & M32 & ~1
            elif op in ("beq", "bne", "blt", "bge", "bltu", "bgeu"):
                taken = {
                    "beq": rs1 == rs2, "bne": rs1 != rs2,
                    "blt": _s32(rs1) < _s32(rs2), "bge": _s32(rs1) >= _s32(rs2),
                    "bltu": rs1 < rs2, "bgeu": rs1 >= rs2,
                }[op]
                if taken:
                    next_pc = (pc + d.imm) & M32
            elif op in ("lb", "lh", "lw", "lbu", "lhu"):
                addr = (rs1 + d.imm) & M32
                size = {"lb": 1, "lbu": 1, "lh": 2, "lhu": 2, "lw": 4}[op]
                if addr % size:
                    raise _Fault(ERR_MISALIGNED)
                word_val = self._read_word(addr & ~3)
                v = (word_val >> (8 * (addr & 3))) & ((1 << (8 * size)) - 1)
                if op in ("lb", "lh") and v >> (8 * size - 1):
                    v -= 1 << (8 * size)
                wd = v & M32
                r.mem_addr = addr
            elif op in ("sb", "sh", "sw"):
                addr = (rs1 + d.imm) & M32
                size = {"sb": 1, "sh": 2, "sw": 4}[op]
                if addr % size:
                    raise _Fault(ERR_MISALIGNED)
                sh = 8 * (addr & 3)
                mask = ((1 << size) - 1) << (addr & 3)
                data = (rs2 << sh) & M32
                bitmask = sum(0xFF << (8 * i) for i in range(4) if mask >> i & 1)
                self._write_word(addr & ~3, data & bitmask, mask)
                r.mem_addr, r.mem_wmask, r.mem_wdata = addr, mask, data & bitmask
            elif op in ("addi", "slti", "sltiu", "xori", "ori", "andi",
                        "slli", "srli", "srai"):
                wd = self._alu(op[:-1] if op not in ("sltiu",) else "sltu", rs1, d.imm & M32)
            elif op in ("add", "sub", "sll", "slt", "sltu", "xor", "srl", "sra", "or", "and"):
                wd = self._alu(op, rs1, rs2)
            elif op == "fence":
                pass
            elif op == "ebreak":
                self.status[h] = HALT_EBREAK
                next_pc = pc
            elif op == "csrrs":
                wd = h if d.imm == 0xF14 else self.now
            else:  # pragma: no cover - decode only produces the ops above
                raise _Fault(ERR_ILLEGAL)

            if next_pc & 3:
                raise _Fault(ERR_MISALIGNED)
            if not (IMEM_BASE <= next_pc < IMEM_BASE + self.imem_bytes):
                raise _Fault(ERR_ACCESS)
        except _Replay:
            self._pending = None
            return None
        except _Fault as f:
            self._pending = None
            self.status[h] = f.code
            return Retire(cycle=self.cycle, hart=h, pc=pc, insn=word, trap=1)

        if wd is not None and d.rd != 0:
            regs[d.rd] = wd & M32
            r.rd, r.rd_wdata = d.rd, wd & M32
        self.pc[h] = next_pc
        self._commit_pending()
        return r

    @staticmethod
    def _alu(op, a, b):
        sh = b & 31
        if op == "add": return (a + b) & M32
        if op == "sub": return (a - b) & M32
        if op == "sll": return (a << sh) & M32
        if op == "slt": return int(_s32(a) < _s32(b))
        if op == "sltu": return int(a < b)
        if op == "xor": return a ^ b
        if op == "srl": return a >> sh
        if op == "sra": return (_s32(a) >> sh) & M32
        if op == "or": return a | b
        if op == "and": return a & b
        raise ValueError(op)

    # ---- memory and MMIO ---------------------------------------------------------------
    # Stores are staged and only applied once the whole instruction is known not to fault
    # (a store never faults after its own address check, so staging is just for clarity).
    _pending = None

    def _commit_pending(self):
        if self._pending:
            self._pending()
            self._pending = None

    def _read_word(self, a):
        if DMEM_BASE <= a < DMEM_BASE + self.dmem_bytes:
            return self.dmem[(a - DMEM_BASE) // 4]
        pk = Ports.decode(a)
        if pk is not None:
            port = self.ports.ports[pk[0]]
            try:
                v = port.read(pk[1], self.now)
            except PortReplay:
                raise _Replay()
            if isinstance(v, tuple):          # RX pop: remove the word when the load commits
                self._pending = lambda: port.rxq.pop(0)
                v = v[1]
            return v & M32
        if MMIO_BASE <= a < MMIO_BASE + MMIO_SIZE:
            return self._mmio_read(a)
        raise _Fault(ERR_ACCESS)

    def _write_word(self, a, data, mask):
        bitmask = sum(0xFF << (8 * i) for i in range(4) if mask >> i & 1)
        if DMEM_BASE <= a < DMEM_BASE + self.dmem_bytes:
            i = (a - DMEM_BASE) // 4

            def do():
                self.dmem[i] = (self.dmem[i] & ~bitmask & M32) | data
            self._pending = do
            return
        if MMIO_BASE <= a < MMIO_BASE + MMIO_SIZE:
            self._mmio_write(a, data, bitmask)
            return
        raise _Fault(ERR_ACCESS)

    def _mmio_read(self, a):
        if a == THREAD_ENABLE:
            return sum(1 << h for h in range(NTHREADS) if self.status[h] == RUNNING)
        if START_PC0 <= a < START_PC0 + 4 * NTHREADS:
            return self.start_pc[(a - START_PC0) // 4] & self._pc_mask
        if a == GPIO_OUT:
            return self.gpio_out
        if a == GPIO_OE:
            return self.gpio_oe
        if a == GPIO_IN:
            # bits 0..6 are the output-only uo_out pins: they read back the GPIO register
            return (self.gpio_in & GPIO_BITS & ~0x7F) | (self.gpio_out & 0x7F)
        if a == NOW:
            return self.now
        return 0   # unmapped MMIO (including write-only WAIT_UNTIL) reads as 0

    def _mmio_write(self, a, data, bitmask):
        pk = Ports.decode(a)
        if pk is not None:
            # Port registers take whole words; a sub-word store writes 0 in the other bytes.
            try:
                self._pending = self.ports.ports[pk[0]].write(pk[1], data & bitmask, self.now)
            except PortReplay:
                raise _Replay()
            return

        def merge(old):
            return (old & ~bitmask & M32) | (data & bitmask)

        if a == WAIT_UNTIL:
            # A partial-word write waits on the value with the unwritten bytes as 0.
            if _s32(self.now - (data & bitmask)) < 0:
                raise _Replay()
            return
        if a == THREAD_ENABLE:
            v = data & bitmask
            starts = [h for h in range(NTHREADS) if v >> h & 1 and self.status[h] != RUNNING]

            def do():
                for h in starts:
                    self.pc[h] = self.start_pc[h] & self._pc_mask
                    self.status[h] = RUNNING
            self._pending = do
        elif START_PC0 <= a < START_PC0 + 4 * NTHREADS:
            i = (a - START_PC0) // 4
            self._pending = lambda: self.start_pc.__setitem__(
                i, merge(self.start_pc[i] & self._pc_mask) & self._pc_mask)
        elif a == GPIO_OUT:
            self._pending = lambda: setattr(self, "gpio_out", merge(self.gpio_out) & GPIO_BITS)
        elif a == GPIO_OE:
            self._pending = lambda: setattr(self, "gpio_oe", merge(self.gpio_oe) & OE_BITS)
        elif a in (GPIO_OUT_SET, GPIO_OUT_CLR, GPIO_OE_SET, GPIO_OE_CLR):
            v = data & bitmask
            name, bits = ("gpio_out", GPIO_BITS) if a < GPIO_OE_SET else ("gpio_oe", OE_BITS)
            clr = a in (GPIO_OUT_CLR, GPIO_OE_CLR)

            def do():
                old = getattr(self, name)
                setattr(self, name, ((old & ~v) if clr else (old | v)) & bits)
            self._pending = do
        # other addresses: write ignored
