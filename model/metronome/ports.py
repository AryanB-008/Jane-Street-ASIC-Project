"""Timed ports and pin mux for the Metronome ISS (Plan 2, Task 2).

The rules here are the reference for the RTL (src/mt_port.v, src/mt_pinmux.v); they are pinned
in docs/superpowers/plans/2026-12-10-plan2-timed-ports.md and refined below.

Timing model (cycle c, NOW = n during that cycle):
- Pin outputs during cycle c come from the port state at the start of c.
- MMIO accesses happen in the core's W stage during c and see the state at the start of c.
  Writes are applied at the end of c, then the port "ticks": it computes its state for c+1.
- OUT_AT(T): captures OUT_VAL when the store commits; the pin shows that level from the cycle
  whose NOW == T (so OUT_VAL can be rewritten right after for the next OUT_AT). If T <= n when the
  store commits (T already reached), it shows from n+1 and LATE is set. This holds for every
  reached T, including T = n - (2^31 - 1), where n + 1 is already 2^31 past T (Plan 3 Task 1:
  before, that one T stayed pending for 2^31 cycles).
- A transfer starts at t0 (first bit driven during cycle t0). It starts as soon as the TX FIFO
  has a word, or at the START_AT time if one is armed. Bit i is driven during
  [t0 + i*P, t0 + (i+1)*P); the in pin is sampled during cycle t0 + i*P + P//2. The next queued
  word starts right after the last bit. Without a word, the out pin rests at its level register
  (set by CFG's idle bit and by OUT_AT).
- Clock out: during bit i with phase p = c - t_i: CPHA=0 -> active when p >= P//2;
  CPHA=1 -> active when p < P//2. Pin level = CPOL xor active; CPOL when no transfer.
- WAIT (write, committing in cycle n) arms a watcher that checks the in pin in every cycle from
  n on (level, or edge against the previous cycle's level). A timeout of `to` periods fires in
  cycle n + to*P. EVENT_TIME (read) blocks while the watcher is armed and has not fired; it
  returns NOW of the cycle that satisfied the condition (or timed out, flagged in STATUS[8]).
  STATUS[10] = a WAIT is armed and has not fired (the non-blocking form of "EVENT_TIME would
  block").
- Start on event (WAIT[2] = 1, Plan 3 Task 1): when the condition is met in cycle E, START_AT is
  armed for E + PERIOD in that cycle, exactly as if START_AT(E + P) had been written in cycle E.
  From the WAIT write until then, the port holds: no transfer starts, so the word that clocks
  the receive can be queued in advance. A timeout does not arm START_AT and keeps the hold
  (nothing to receive); a START_AT write, or a WAIT write with bit 2 clear, ends the hold (and
  cancels the start on event). Not a field of its own; hold = the flag `soe` below.
- CFG keeps only its defined bits ([20:0], [30] and [31]); PERIOD is clamped to 2..65535 and WIDTH
  to 1..32. Do not change PERIOD/WIDTH or the CFG bit order (LSB first) while a transfer is
  running (the RTL fixes the bit order when the word starts; undefined, owner 2026-12-14), and do not change PERIOD
  while a WAIT with a timeout or with start on event is armed and has not fired (the RTL
  counts periods and adds PERIOD at the event; the result is undefined).
- Blocking accesses (TX full, RX empty, OUT_AT pending, EVENT not yet) replay in the core and
  have no side effect.

Edge capture ("sniffer", Plan 3 Task 2), CFG[30] = SNIFF:
- While SNIFF is set (CFG value after this cycle's write), every cycle n whose in-pin level
  differs from the level in cycle n-1 (the same `prev_in` the WAIT edge conditions use; it is
  tracked in every cycle, sniffing or not) pushes one word into the RX FIFO at the end of n:
      word = (level << 31) | (n & 0x7FFF_FFFF)      level = the new level, n = NOW of cycle n
  So a word is pushed exactly for each change, and its time is the first cycle that saw the
  new level. A port captures one pin (its in pin); four ports can capture four pins.
- RX FIFO full (after this cycle's pop): the word is dropped and STATUS[9] RX_OVERFLOW is set
  (sticky, write 1 to clear). Edges are never lost silently.
- While SNIFF is set, the shifter's own received words are not pushed (the RX FIFO belongs to
  the capture); transfers, TX, OUT_AT, WAIT and CRC work as usual. SNIFF does not need
  ENABLE (bit 31): a capture-only port with ENABLE = 0 claims no pins.
- Setting SNIFF compares from the write cycle on, against the previous cycle's level, so no
  word appears unless the pin really changed. Rule: do not change the in pin in a CFG write
  whose result has SNIFF set (select the pin with SNIFF clear first, then set SNIFF; the
  RTL's pin select follows CFG one cycle later than the ISS's, undefined otherwise).
- Relation to the pads: in pins 0..6 read back the pin-mux output, which the pad shows one
  cycle later, so pad edge = word time + 1. Pins 7..19 are the synchronized pad inputs: the
  word time is the cycle the synchronized level changed (2-3 cycles after the pad).
- The 31-bit time wraps every 2^31 cycles (35.8 s at 60 MHz); software extends it against a
  later NOW (mt_sniff_time() in sw/include/metronome.h).
"""

from .crc import Crc     # same one-cycle rules as src/mt_crc.v

M32 = 0xFFFF_FFFF
NPORTS = 4
PORT_BASE = 0x2000_1000
PORT_STRIDE = 0x100
FIFO_DEPTH = 4
PIN_NONE = 31
NPINS = 20
OUT_PINS = 15            # GPIO bits 0..14 can drive (uo_out[0..6], uio[0..7])
UIO_FIRST = 7            # uio pins have output enables (open-drain possible)

# register offsets
CFG, PERIOD, WIDTH, TX, RX, STATUS, START_AT, OUT_VAL, OUT_AT, WAIT, EVENT_TIME = (
    0x00, 0x04, 0x08, 0x0C, 0x10, 0x14, 0x18, 0x1C, 0x20, 0x24, 0x28)
CRC_POLY, CRC_VALUE, CRC_CFG = 0x40, 0x44, 0x48

# CFG fields
def cfg_out_pin(c): return c & 31
def cfg_in_pin(c): return (c >> 5) & 31
def cfg_clk_pin(c): return (c >> 10) & 31
def cfg_lsb_first(c): return (c >> 15) & 1
def cfg_idle(c): return (c >> 16) & 1
def cfg_clk_en(c): return (c >> 17) & 1
def cfg_cpol(c): return (c >> 18) & 1
def cfg_cpha(c): return (c >> 19) & 1
def cfg_od(c): return (c >> 20) & 1
def cfg_enable(c): return (c >> 31) & 1
def cfg_sniff(c): return (c >> 30) & 1          # edge capture (Plan 3 Task 2)

WAIT_LOW, WAIT_HIGH, WAIT_RISE, WAIT_FALL = 0, 1, 2, 3
WAIT_START = 1 << 2          # start on event: START_AT = event time + PERIOD
ST_WAIT_ARMED = 1 << 10      # STATUS: WAIT armed, not fired
CFG_MASK = 0xC01F_FFFF          # defined CFG bits: [20:0], [30] SNIFF, [31] ENABLE


def _reached(now, t):
    """(int32)(now - t) >= 0"""
    return ((now - t) & M32) < 0x8000_0000


class Replay(Exception):
    """The access cannot complete this cycle; the core replays it."""


class Port:
    def __init__(self, k):
        self.k = k
        self.cfg = 0
        self.period = 2
        self.width = 8
        self.txq = []
        self.rxq = []
        self.late = 0
        self.timed_out = 0
        self.rx_overflow = 0
        self.start_armed = False
        self.start_time = 0
        self.out_val = 0
        self.out_level = 0              # level when no bit is being shifted
        self.oat_pending = False
        self.oat_time = 0
        self.oat_val = 0
        self.oat_now = False            # late OUT_AT: acts at the end of the commit cycle
        self.soe = False                # start on event armed (holds transfer starts)
        self.wait_armed = False
        self.wait_fired = False
        self.wait_cond = 0
        self.wait_deadline = None
        self.event_time = 0
        self.prev_in = 0
        # shifter
        self.busy = False
        self.t0 = 0
        self.word = 0
        self.rxword = 0
        self.crc = Crc()
        self.crc_w = {}            # CRC register writes of this cycle, applied in tick()

    # ---- derived outputs for the current cycle --------------------------------------------
    def _bit_index(self, n):
        return ((n - self.t0) & M32) // self.period

    def data_out(self, n):
        if self.busy:
            i = self._bit_index(n)
            pos = i if cfg_lsb_first(self.cfg) else self.width - 1 - i
            return (self.word >> pos) & 1
        return self.out_level

    def clk_out(self, n):
        cpol = cfg_cpol(self.cfg)
        if not self.busy:
            return cpol
        p = ((n - self.t0) & M32) % self.period
        half = self.period // 2
        active = (p >= half) if cfg_cpha(self.cfg) == 0 else (p < half)
        return cpol ^ int(active)

    def status(self):
        return (len(self.txq) | (len(self.rxq) << 3) | (int(self.busy) << 6) |
                (self.late << 7) | (self.timed_out << 8) | (self.rx_overflow << 9) |
                (int(self.wait_armed and not self.wait_fired) << 10))

    # ---- MMIO (W stage): reads return a value or raise Replay; writes return a commit fn ----
    def read(self, off, n):
        if off == CFG: return self.cfg
        if off == PERIOD: return self.period
        if off == WIDTH: return self.width
        if off == RX:
            if not self.rxq:
                raise Replay()
            return ("pop", self.rxq[0])
        if off == STATUS: return self.status()
        if off == OUT_VAL: return self.out_val
        if off == EVENT_TIME:
            if self.wait_armed and not self.wait_fired:
                raise Replay()
            return self.event_time
        if off == CRC_POLY: return self.crc.poly
        if off == CRC_VALUE: return self.crc.value
        if off == CRC_CFG: return self.crc.cfg
        return 0

    def write(self, off, v, n):
        """Check readiness now (raise Replay) and return the action applied at end of cycle."""
        if off == TX:
            if len(self.txq) >= FIFO_DEPTH:
                raise Replay()
            return lambda: self.txq.append(v)
        if off == OUT_AT:
            if self.oat_pending:
                raise Replay()
            late = _reached(n, v)

            def act():
                self.oat_pending, self.oat_time, self.oat_val = True, v, self.out_val
                if late:
                    self.late = 1
                    self.oat_now = True
            return act
        if off == CFG:
            def act():
                self.cfg = v & CFG_MASK
                self.out_level = cfg_idle(v)
            return act
        if off == PERIOD: return lambda: setattr(self, "period", max(2, v & 0xFFFF))
        if off == WIDTH: return lambda: setattr(self, "width", min(32, max(1, v & 63)))
        if off == STATUS:
            def act():
                if v & 0x80: self.late = 0
                if v & 0x100: self.timed_out = 0
                if v & 0x200: self.rx_overflow = 0
            return act
        if off == START_AT:
            def act():
                self.start_armed, self.start_time = True, v
                self.soe = False
            return act
        if off == OUT_VAL: return lambda: setattr(self, "out_val", v & 1)
        if off == WAIT:
            def act():
                self.wait_armed, self.wait_fired = True, False
                self.wait_cond = v & 3
                self.soe = bool(v & WAIT_START)
                to = (v >> 16) & 0xFFFF
                self.wait_deadline = ((n + to * self.period) & M32) if to else None
                self.timed_out = 0
            return act
        if off == CRC_POLY: return lambda: self.crc_w.__setitem__("poly", v)
        if off == CRC_VALUE: return lambda: self.crc_w.__setitem__("value", v)
        if off == CRC_CFG: return lambda: self.crc_w.__setitem__("cfg", v)
        return lambda: None

    # ---- end of cycle n: compute the state for cycle n+1 -------------------------------------
    def tick(self, n, pin_in):
        """pin_in: the synchronized level of this port's in pin during cycle n (0 if none)."""
        # watcher
        if self.wait_armed and not self.wait_fired:
            c = self.wait_cond
            hit = ((c == WAIT_LOW and pin_in == 0) or (c == WAIT_HIGH and pin_in == 1) or
                   (c == WAIT_RISE and self.prev_in == 0 and pin_in == 1) or
                   (c == WAIT_FALL and self.prev_in == 1 and pin_in == 0))
            if hit:
                self.wait_fired, self.event_time = True, n
                if self.soe:            # as if START_AT(n + P) were written in this cycle
                    self.soe = False
                    self.start_armed, self.start_time = True, (n + self.period) & M32
            elif self.wait_deadline is not None and n == self.wait_deadline:
                self.wait_fired, self.event_time, self.timed_out = True, n, 1
        # edge capture: compare with the previous cycle's level before prev_in moves on
        sniff_edge = cfg_sniff(self.cfg) and pin_in != self.prev_in
        self.prev_in = pin_in
        # shifter: sample / feed CRC / end of transfer during cycle n
        crc_bit = None
        if self.busy:
            off = (n - self.t0) & M32
            i, p = off // self.period, off % self.period
            pos = i if cfg_lsb_first(self.cfg) else self.width - 1 - i
            if p == 0 and self.crc.feed == 1:
                crc_bit = (self.word >> pos) & 1
            if p == self.period // 2:
                if cfg_in_pin(self.cfg) != PIN_NONE:
                    self.rxword |= pin_in << pos
                if self.crc.feed == 2:
                    crc_bit = pin_in
                if (i == self.width - 1 and cfg_in_pin(self.cfg) != PIN_NONE
                        and not cfg_sniff(self.cfg)):
                    if len(self.rxq) < FIFO_DEPTH:
                        self.rxq.append(self.rxword)
                    else:
                        self.rx_overflow = 1
            if off == self.width * self.period - 1:
                self.busy = False
        # ---- edge capture (Plan 3 Task 2): one word per in-pin change, or overflow
        if sniff_edge:
            if len(self.rxq) < FIFO_DEPTH:
                self.rxq.append((pin_in << 31) | (n & 0x7FFF_FFFF))
            else:
                self.rx_overflow = 1
        # CRC: this cycle's register writes and fed bit, by the RTL's one-cycle rules
        self.crc.cycle(cfg=self.crc_w.get("cfg"), poly=self.crc_w.get("poly"),
                       value=self.crc_w.get("value"), bit=crc_bit)
        self.crc_w = {}
        # start of a transfer at n+1
        if not self.busy and self.txq and cfg_enable(self.cfg) and not self.soe:
            go = (not self.start_armed) or _reached((n + 1) & M32, self.start_time)
            if go:
                if self.start_armed and ((n + 1 - self.start_time) & M32) != 0:
                    self.late = 1           # the word (or START_AT itself) came after T
                self.start_armed = False
                self.busy, self.t0 = True, (n + 1) & M32
                self.word = self.txq.pop(0)
                self.rxword = 0
        # OUT_AT
        if self.oat_pending and (self.oat_now or _reached((n + 1) & M32, self.oat_time)):
            self.out_level, self.oat_pending, self.oat_now = self.oat_val, False, False


class Ports:
    """The four ports, their MMIO window and the pin mux."""

    def __init__(self):
        self.ports = [Port(k) for k in range(NPORTS)]

    @staticmethod
    def decode(addr):
        if PORT_BASE <= addr < PORT_BASE + NPORTS * PORT_STRIDE:
            return (addr - PORT_BASE) // PORT_STRIDE, (addr - PORT_BASE) % PORT_STRIDE
        return None

    # pin mux for cycle n: returns (pad value bits 0..14, uio output enables bits 0..7) given the
    # GPIO registers. A port claims its out pin and clock-out pin while enabled; lower k wins.
    def pads(self, n, gpio_out, gpio_oe):
        val, oe = gpio_out & ((1 << OUT_PINS) - 1), gpio_oe & 0xFF
        claimed = 0
        for p in self.ports:
            if not cfg_enable(p.cfg):
                continue
            for pin, level, od in ((cfg_out_pin(p.cfg), p.data_out(n), cfg_od(p.cfg)),
                                   (cfg_clk_pin(p.cfg) if cfg_clk_en(p.cfg) else PIN_NONE,
                                    p.clk_out(n), cfg_od(p.cfg))):
                if pin >= OUT_PINS or (claimed >> pin) & 1:
                    continue
                claimed |= 1 << pin
                if od and pin >= UIO_FIRST:
                    # open-drain: drive 0 or release; the pad value is 0 either way
                    val &= ~(1 << pin)
                    oe = (oe & ~(1 << (pin - UIO_FIRST))) | ((0 if level else 1) << (pin - UIO_FIRST))
                else:
                    val = (val & ~(1 << pin)) | (level << pin)
                    if pin >= UIO_FIRST:
                        oe |= 1 << (pin - UIO_FIRST)
        return val, oe

    def tick(self, n, pin_levels):
        """pin_levels(i) -> synchronized level of pin i (0..19) during cycle n."""
        for p in self.ports:
            ip = cfg_in_pin(p.cfg)
            p.tick(n, pin_levels(ip) if ip < NPINS else 0)
