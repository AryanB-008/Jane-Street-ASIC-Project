"""Constrained-random, deadlock-free timed-port programs (for the GPU fuzz and RTL lockstep).

gen_port_program(seed) returns a Program (as rgen.Program, plus `inputs`: a {cycle: gpio_in}
schedule for the external pins). Thread h drives only its own port h (it may read the others),
in a 256-word code region:
  - prologue: x9 = port h base, x11 = MMIO base, x14 = DMEM base;
  - "sessions": wait until the port is idle (STATUS busy and TX level both 0), then write
    PERIOD / WIDTH / CFG in random order (random pins incl. shared/conflicting ones, LSB/MSB,
    idle level, clock out with CPOL/CPHA, open-drain, sometimes disabled or out-of-range
    values that the registers clamp);
  - random port operations between configurations: TX pushes (bounded, only while enabled),
    RX pops (only as many as are guaranteed to arrive), STATUS reads and write-1-to-clear,
    START_AT and OUT_AT near NOW (future or past -> LATE), OUT_VAL, WAIT always with a timeout
    (or WAIT_LOW on an unconnected pin, which fires at once), EVENT_TIME, CRC registers,
    reads of every register (also of other ports and unmapped offsets), GPIO_IN/OUT/OE,
    NOW + WAIT_UNTIL, and a little ALU work;
  - Plan 3 Task 1: WAIT with start on event (WAIT[2]): optionally idle-wait and queue 1..3
    words that the hold keeps back, EVENT_TIME, then if it timed out (the hold stays) release it
    with START_AT or a plain WAIT; STATUS reads while a WAIT is armed (STATUS[10]); GPIO
    set/clear aliases (word and sub-word); OUT_AT exactly at the wrap edge
    (T = commit - (2^31 - 1), after a late OUT_AT that makes sure none is pending);
  - edge capture (own random stream, see _Thread): 15% of configurations then set CFG[30]
    SNIFF with a second CFG write (same in pin), sometimes with ENABLE = 0; while sniffing,
    TX words add no guaranteed RX word and pops are guarded by STATUS (RX level != 0);
  - external clock (Plan 3 Task 3, own random stream `rx`, see gen_port_program): 25% of
    configurations set CFG[21] EXTCLK with the program's clock pin CK (an input pin 7..19 that
    the input schedule toggles every `half` cycles until cycle 60000), sometimes FRAME
    (CFG[22]) and the program's data pin D (flipped at random clock events, so data changes
    also land in clock cycles). With FRAME, words can be aborted: pops are then guarded by
    STATUS like while sniffing;
  - ebreak.
PERIOD is only written after any WAIT has fired (EVENT_TIME read first), because RTL and ISS
differ on a timeout whose PERIOD changes while it runs. Nothing can block forever: TX words always drain (port enabled, START_AT at most ~1500
cycles ahead), OUT_AT times are near, every WAIT has a timeout, and RX pops never exceed the
words that will certainly arrive. Every program halts within RUN_CYCLES.
"""
import random

from . import enc as E
from .rgen import Program

REGION_WORDS = 256
PORT_BASE = 0x2000_1000
MMIO_BASE = 0x2000_0000
DMEM_BASE = 0x1000_0000
R_PORT, R_V, R_T, R_MMIO, R_LOOP, R_BASE = 9, 10, 12, 11, 13, 14
FREE = [1, 2, 3, 4, 5, 6, 7, 8, 15]          # destinations of reads
RUN_CYCLES = 6_000                            # fixed run length for comparisons

CFG, PERIOD, WIDTH, TX, RX, STATUS, START_AT, OUT_VAL, OUT_AT, WAIT, EVENT_TIME = (
    0x00, 0x04, 0x08, 0x0C, 0x10, 0x14, 0x18, 0x1C, 0x20, 0x24, 0x28)
CRC_POLY, CRC_VALUE, CRC_CFG = 0x40, 0x44, 0x48
READABLE = [CFG, PERIOD, WIDTH, STATUS, OUT_VAL, EVENT_TIME, CRC_POLY, CRC_VALUE, CRC_CFG,
            TX, START_AT, OUT_AT, WAIT, 0x2C, 0x30, 0x4C, 0xFC]


SNIFF = 1 << 30            # CFG edge capture (Plan 3 Task 2)
EXTCLK, FRAME = 1 << 21, 1 << 22     # external clock (Plan 3 Task 3)
CLOCK_END = 60_000                   # the external clock toggles until this cycle


class _Thread:
    def __init__(self, r, h, budget, rs=None, ext=None):
        self.r, self.h, self.budget = r, h, budget
        # Edge-capture choices come from their own random stream `rs`, so programs whose
        # threads never sniff are the same as before the feature (selected seeds stay valid).
        self.rs = rs
        self.sniff = False
        # external clock: ext = (random stream, clock pin, data pin) or None
        self.ext = ext
        self.used_ext = False
        self.unsure = False          # RX words not guaranteed (sniffing, or FRAME aborts)
        self.w = []
        self.enabled = False
        self.in_pin = 31
        self.avail = 0            # RX words certainly poppable
        self.pushes = 0           # TX pushes since the last configuration
        self.period, self.width = 2, 8
        self.wait_pending = False   # a WAIT may still be armed (not yet fired)

    def room(self, n):
        return len(self.w) + n <= self.budget

    def emit(self, *ws):
        self.w.extend(ws)

    def setreg(self, off, v, store=E.sw):
        self.emit(*E.li(R_V, v), store(R_V, R_PORT, off))

    def rd(self):
        return self.r.choice(FREE)

    # ---------------------------------------------------------------- atoms
    def configure(self):
        r = self.r
        # A pending WAIT timeout must not see a PERIOD change: the ISS fixes the deadline at
        # the WAIT (n + to*P), the RTL reloads its period counter from PERIOD (open question,
        # see docs/STATUS.md 2026-12-11). Wait for it to fire first.
        if self.wait_pending:
            self.emit(E.lw(self.rd(), R_PORT, EVENT_TIME))
            self.wait_pending = False
        # wait for idle: lw t, STATUS; andi t, t, 0x47; bne t, x0, -8
        self.emit(E.lw(R_T, R_PORT, STATUS), E.andi(R_T, R_T, 0x47), E.bne(R_T, 0, -8))
        p = r.choice([2, 2, 3, 4, 5, 7, 8, 10, 16, 23] + [r.randint(2, 24)] * 3)
        wmax = max(1, min(32, 200 // p))
        wd = r.choice([1, wmax, r.randint(1, wmax), r.randint(1, wmax)])
        pv = p if r.random() < 0.85 else (p | 0x10000 if p > 2 else r.choice([0, 1, 0x10001]))
        wv = wd if r.random() < 0.9 else (0 if wd == 1 else (wd | 64 if wd < 32 else 40))
        pin_out = r.choice(list(range(15)) * 4 + [31, 31, r.randint(15, 30)])
        pin_in = r.choice(list(range(20)) * 2 + [31, 31, 31, r.randint(20, 30)])
        if r.random() < 0.25:
            pin_in = pin_out                       # loopback through the pad
        pin_clk = r.choice(list(range(15)) + [31, pin_out])
        en = r.random() < 0.9
        cfg = (pin_out | pin_in << 5 | pin_clk << 10 | r.getrandbits(1) << 15 |
               r.getrandbits(1) << 16 | (r.random() < 0.4) << 17 | r.getrandbits(1) << 18 |
               r.getrandbits(1) << 19 | (r.random() < 0.25) << 20 | en << 31)
        if r.random() < 0.1:
            cfg |= (r.getrandbits(10) << 21) & ~(3 << 21)   # undefined bits: dropped by the register
        cfg &= ~SNIFF                              # bit 30 is SNIFF now: chosen below
        frame = False
        if self.ext is not None and self.ext[0].random() < 0.25:
            rx, ck, dp = self.ext
            cfg = (cfg & ~(31 << 10)) | ck << 10 | EXTCLK
            if rx.random() < 0.6:
                cfg = (cfg & ~(31 << 5)) | dp << 5
                pin_in = dp
            if rx.random() < 0.4:
                cfg |= FRAME
                frame = True
            self.used_ext = True
        ops = [(PERIOD, pv), (WIDTH, wv), (CFG, cfg)]
        r.shuffle(ops)
        for off, v in ops:
            self.setreg(off, v)
        self.period, self.width = p, wd
        self.enabled, self.in_pin, self.pushes = en, pin_in, 0
        # ---- edge capture: SNIFF is set by a second CFG write with the same in pin (the
        # rule: never change the in pin in a write that leaves SNIFF set)
        self.sniff = self.rs is not None and self.rs.random() < 0.15
        self.unsure = self.sniff or frame
        if self.sniff:
            if self.rs.random() < 0.3:
                cfg &= ~(1 << 31)                  # capture-only port: claims no pins
                self.enabled = False
            self.setreg(CFG, cfg | SNIFF)

    def push(self):
        r = self.r
        if not self.enabled or self.pushes >= 6:
            return
        for _ in range(r.randint(1, 3)):
            if self.pushes >= 6:
                break
            c = r.random()
            if c < 0.85:
                self.setreg(TX, r.getrandbits(32))
            elif c < 0.93:
                self.emit(*E.li(R_V, r.getrandbits(32)), E.sb(R_V, R_PORT, TX + r.randrange(4)))
            else:
                self.emit(*E.li(R_V, r.getrandbits(32)), E.sh(R_V, R_PORT, TX + 2 * r.randrange(2)))
            self.pushes += 1
            if self.in_pin != 31 and not self.unsure:  # sniffing: the shifter pushes no word
                self.avail = min(4, self.avail + 1)

    def pop(self):
        if self.unsure and self.avail == 0:
            # edge words may or may not be there: pop only if STATUS shows one
            # lw t, STATUS; andi t, t, 0x38; beq t, x0, +8; lw rd, RX
            self.emit(E.lw(R_T, R_PORT, STATUS), E.andi(R_T, R_T, 0x38), E.beq(R_T, 0, 8),
                      E.lw((self.rs or self.r).choice(FREE), R_PORT, RX))
            return
        if self.avail > 0:
            op = self.r.choice([E.lw, E.lw, E.lw, E.lbu, E.lh])
            off = RX + (self.r.choice([0, 1, 2, 3]) if op is E.lbu else
                        self.r.choice([0, 2]) if op is E.lh else 0)
            self.emit(op(self.rd(), R_PORT, off))
            self.avail -= 1

    def near_time(self, off, lo, hi):
        """store NOW + k (k in lo..hi) or a small absolute time to `off`"""
        r = self.r
        if r.random() < 0.8:
            self.emit(E.lw(R_T, R_MMIO, 0x200), E.addi(R_T, R_T, r.randint(lo, hi)),
                      E.sw(R_T, R_PORT, off))
        else:
            self.setreg(off, r.randint(0, 1500))

    def wait(self):
        r = self.r
        if self.in_pin in range(20, 32) and r.random() < 0.3:
            self.setreg(WAIT, 0)                   # WAIT_LOW on an unconnected pin: fires at once
        else:
            # bits 3..10 are undefined (ignored); bit 2 (start on event) only in wait_start()
            self.setreg(WAIT, r.randrange(4) | r.randint(1, 12) << 16 | r.getrandbits(8) << 3)
        if r.random() < 0.6:
            self.emit(E.lw(self.rd(), R_PORT, EVENT_TIME))
            self.wait_pending = False
        else:
            self.wait_pending = True

    def wait_start(self):
        """WAIT with start on event. Bounded: the hold always ends (event, or released after a
        timeout), and words are only queued behind the hold after an idle-wait (FIFO empty)."""
        r = self.r
        held = self.enabled and r.random() < 0.6 and self.pushes < 6
        if held:
            self.emit(E.lw(R_T, R_PORT, STATUS), E.andi(R_T, R_T, 0x47), E.bne(R_T, 0, -8))
        self.setreg(WAIT, r.randrange(4) | 4 | r.randint(1, 12) << 16 | r.getrandbits(4) << 3)
        if r.random() < 0.4:
            self.emit(E.lw(self.rd(), R_PORT, STATUS))      # STATUS[10]: armed
        if held:
            for _ in range(r.randint(1, 3)):
                if self.pushes >= 6:
                    break
                self.setreg(TX, r.getrandbits(32))
                self.pushes += 1
                if self.in_pin != 31 and not self.unsure:
                    self.avail = min(4, self.avail + 1)
        self.emit(E.lw(self.rd(), R_PORT, EVENT_TIME))
        self.wait_pending = False
        # timed out -> the hold is still on: end it
        if r.random() < 0.7:
            rel = [E.lw(R_T, R_MMIO, 0x200), E.addi(R_T, R_T, r.randint(-20, 80)),
                   E.sw(R_T, R_PORT, START_AT)]
        else:
            rel = E.li(R_V, r.randrange(4) | r.randint(1, 6) << 16) + [E.sw(R_V, R_PORT, WAIT)]
            self.wait_pending = True
        self.emit(E.lw(R_T, R_PORT, STATUS), E.andi(R_T, R_T, 0x100),
                  E.beq(R_T, 0, 4 * (len(rel) + 1)), *rel)

    def out_at_wrap(self):
        """OUT_AT with T exactly 2^31 - 1 behind its commit cycle (reached, but NOW + 1 reads as
        2^31 ahead). A late OUT_AT first makes sure none is pending, so the second store does
        not replay and its commit cycle is known: lw NOW at c, then lui, addi, add, sw at c+16."""
        r = self.r
        self.emit(E.lw(R_T, R_MMIO, 0x200), E.addi(R_T, R_T, -5), E.sw(R_T, R_PORT, OUT_AT))
        if r.random() < 0.7:
            self.setreg(OUT_VAL, r.getrandbits(1))
        k = r.choice([16, 16, 16, 17, 40])               # 16: exactly the edge
        self.emit(E.lw(R_T, R_MMIO, 0x200), E.lui(R_V, 0x80000), E.addi(R_V, R_V, 1 + k),
                  E.add(R_T, R_T, R_V), E.sw(R_T, R_PORT, OUT_AT))

    def crc(self):
        r = self.r
        c = r.random()
        if c < 0.4:
            self.setreg(CRC_CFG, r.randrange(32) | r.getrandbits(1) << 5 | r.randrange(4) << 7 |
                        (r.getrandbits(32) if r.random() < 0.1 else 0))
        elif c < 0.7:
            self.setreg(CRC_POLY, r.choice([0x07, 0x05, 0x8005, 0x1021, 0x4599, 0x04C11DB7,
                                            r.getrandbits(32)]))
        else:
            self.setreg(CRC_VALUE, r.choice([0, 0xFFFF_FFFF, r.getrandbits(32)]))

    def read(self):
        r = self.r
        if r.random() < 0.8:
            off = r.choice(READABLE)
            self.emit(E.lw(self.rd(), R_PORT, off))
            if off == EVENT_TIME:
                self.wait_pending = False
        else:                                      # another port: read-only, never blocks
            k = r.choice([k for k in range(4) if k != self.h])
            self.emit(E.lw(self.rd(), R_PORT, 0x100 * (k - self.h) +
                           r.choice([CFG, STATUS, OUT_VAL, CRC_VALUE, PERIOD])))

    def gpio(self):
        r = self.r
        c = r.random()
        if c < 0.4:
            self.emit(E.lw(self.rd(), R_MMIO, 0x108))
        elif c < 0.55:                             # set/clear aliases, word or sub-word
            off = r.choice([0x110, 0x114, 0x118, 0x11C])
            st = r.choice([E.sw, E.sw, E.sw, E.sb, E.sh])
            if st is E.sb:
                off += r.randrange(4)
            elif st is E.sh:
                off += 2 * r.randrange(2)
            self.emit(*E.li(R_V, r.getrandbits(20)), st(R_V, R_MMIO, off))
            if r.random() < 0.2:
                self.emit(E.lw(self.rd(), R_MMIO, r.choice([0x100, 0x104, 0x110, 0x11C])))
        elif c < 0.8:
            self.emit(*E.li(R_V, r.getrandbits(20)), E.sw(R_V, R_MMIO, 0x100))
        else:
            self.emit(*E.li(R_V, r.getrandbits(8)), E.sw(R_V, R_MMIO, 0x104))

    def misc(self):
        r = self.r
        c = r.random()
        if c < 0.4:
            self.emit(E.lw(R_T, R_MMIO, 0x200), E.addi(R_T, R_T, r.randint(-8, 60)),
                      E.sw(R_T, R_MMIO, 0x204))
        elif c < 0.7:
            self.emit(E.sw(r.choice(FREE), R_BASE, 4 * r.randrange(64)))
        else:
            self.emit(E.add(self.rd(), r.choice(FREE), r.choice(FREE)))

    def body(self):
        r = self.r
        self.configure()
        sessions = 1
        while self.room(28):
            c = r.random()
            if c < 0.07 and sessions < 4:
                self.configure()
                sessions += 1
            elif c < 0.27:
                self.push()
            elif c < 0.37:
                self.pop()
            elif c < 0.45:
                self.near_time(START_AT, -30, 150)
            elif c < 0.50:
                self.setreg(OUT_VAL, r.getrandbits(32) if r.random() < 0.2 else r.getrandbits(1))
            elif c < 0.58:
                self.near_time(OUT_AT, -20, 120)
            elif c < 0.62:
                self.wait()
            elif c < 0.655:
                self.wait_start()
            elif c < 0.665:
                self.out_at_wrap()
            elif c < 0.70:
                self.setreg(STATUS, r.choice([0x80, 0x100, 0x200, 0x380, r.getrandbits(32)]))
            elif c < 0.77:
                self.crc()
            elif c < 0.87:
                self.read()
            elif c < 0.88:                         # writes to read-only / unmapped offsets
                self.setreg(r.choice([RX, EVENT_TIME, 0x2C, 0x4C, 0xFC]), r.getrandbits(32))
            elif c < 0.94:
                self.gpio()
            else:
                self.misc()


def gen_port_program(seed: int) -> Program:
    r = random.Random(seed ^ 0x5EED_9077)
    rs = random.Random(seed ^ 0x5A1F_F000)       # edge-capture choices (see _Thread)
    rx = random.Random(seed ^ 0xE7C1_0C00)       # external-clock choices (see _Thread)
    ck = rx.randrange(7, 20)
    dp = rx.choice([q for q in range(7, 20) if q != ck])
    half = rx.randint(2, 6)
    imem, starts, used_ext = [], [], False
    for h in range(4):
        pro = (E.li(R_PORT, PORT_BASE + 0x100 * h) + E.li(R_MMIO, MMIO_BASE) +
               E.li(R_BASE, DMEM_BASE))
        t = _Thread(r, h, budget=r.randint(40, REGION_WORDS - len(pro) - 4), rs=rs,
                    ext=(rx, ck, dp))
        t.body()
        used_ext |= t.used_ext
        words = pro + t.w + [E.EBREAK]
        assert len(words) <= REGION_WORDS
        starts.append(h * REGION_WORDS * 4)
        imem += words + [0] * (REGION_WORDS - len(words))
    inputs = {0: r.getrandbits(20)}
    for _ in range(r.randint(0, 12)):
        inputs[r.randint(1, 5000)] = r.getrandbits(20)
    if used_ext:
        inputs = _with_clock(inputs, rx, ck, dp, half)
    p = Program(imem=imem, start_pc=starts, mask=0xF, dmem=[r.getrandbits(32) for _ in range(64)])
    p.inputs = inputs
    return p


def _with_clock(inputs, rx, ck, dp, half):
    """The schedule with pin ck toggling every `half` cycles (from a random start until
    CLOCK_END) and pin dp flipped at random clock events or between them; the other bits keep
    the original schedule."""
    t = rx.randint(20, 200)
    ckv, dv, ev = 0, rx.getrandbits(1), {}
    while t < CLOCK_END:
        ckv ^= 1
        if rx.random() < 0.5:
            dv ^= 1
        ev[t] = (ckv, dv)
        if rx.random() < 0.2:                    # a data change between clock edges
            dv ^= 1
            ev[t + 1] = (ckv, dv)
        t += half if half > 1 else 2
    base = sorted(inputs.items())
    out, bi, cur, cd = {}, 0, 0, (0, ev.get(0, (0, 0))[1])
    for c in sorted(set(inputs) | set(ev)):
        while bi < len(base) and base[bi][0] <= c:
            cur = base[bi][1]
            bi += 1
        if c in ev:
            cd = ev[c]
        m = ~((1 << ck) | (1 << dp))
        out[c] = (cur & m) | (cd[0] << ck) | (cd[1] << dp)
    return out
