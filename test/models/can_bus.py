"""CAN 2.0A/B bus model: reference nodes, a wired-AND bus, and a monitor that checks the device
under test (the chip) bit by bit.

Written from the Bosch "CAN Specification 2.0" (parts A and B: frame formats, bit stuffing,
CRC, error handling, fault confinement, bit timing with hard synchronization and
resynchronization), not from the chip's driver. Plain Python, no simulator: whoever steps it
calls `bus.advance(t, txd)` with the chip's TXD level at time t (chip clock cycles) and gets
the chip's RXD level back; `bus.next_t` is when it next needs a call if TXD does not change.

    bus = CanBus(bit=240)                                  # 250 kbit/s at 60 MHz
    a = bus.node("a", offset=0.002)                        # clock 0.2 % slow, sends and ACKs
    a.send(Frame(0x123, data=b"hi"))
    rxd = bus.advance(t, txd)                              # 0 = dominant
    a.received, a.sent, a.log                              # what node a saw
    bus.monitor.violations                                 # rules the chip broke
    bus.monitor.frames                                     # every frame on the bus

Levels: 0 = dominant, 1 = recessive. `Frame.wire()` gives the bits of a frame on the wire.

CanNode: a complete controller: sends with arbitration and automatic retransmission, receives,
ACKs, sends error and overload flags, keeps the error counters (error passive, bus off).
Settings: clock `offset` (bit time * (1 + offset)), `sample` point, `sjw`, input `delay` in
cycles (transceiver and cable), `ack=False` (listen only), `ack_from` (no ACK before that
time), `crc_blind` (takes and ACKs frames with a wrong CRC). Faults for tests: `corrupt` (for each of the next frames it sends: None, or {wire bit
index: level} up to the CRC delimiter) and `jam(...)` (drive some bits of any frame).

CanMonitor: follows the bus like a receiving node, with the exact bit time, and looks at the
chip's own TXD pin next to the bus level. It reports in `violations` whenever the chip
  - starts a frame before the bus has been free for the intermission (or suspend) time;
  - sends on after it lost the arbitration, or drives a bit of somebody else's frame;
  - as a transmitter breaks the stuff rule, the CRC, a fixed-form bit or the frame format;
  - does not ACK a good frame, or ACKs a bad one or its own;
  - does not send an error flag (six dominant bits) right after an error it must see, or
    sends one without an error, or with a wrong length. For this the monitor keeps the chip's
    error counters by the rules of section 8 (`chip_tec`, `chip_rec`; not the "+8" for a
    dominant bit after a receiver's flag): an error passive chip must not drive the flag and
    must wait 8 bits longer after its own frames, a chip that is bus off must not drive at all
    until 128 times 11 recessive bits have passed;
  - moves an edge of TXD off its bit grid: while it is sending every TXD edge must be a whole
    number of bit times (within `tol` cycles) after its start of frame, or, if it joined the
    frame of another node, after its first edge, which must be within `join_tol` cycles of a
    bit boundary seen from that start of frame; an ACK must be one bit long and start within
    `ack_tol` (part of a bit) of the bit boundary, an error flag within `flag_tol`.
"""
from __future__ import annotations

from dataclasses import dataclass, field

__all__ = ["Frame", "crc15", "stuff", "CanNode", "CanMonitor", "CanBus"]

DOM, REC = 0, 1
CRC_POLY = 0x4599                     # x^15+x^14+x^10+x^8+x^7+x^4+x^3+1, without x^15


def crc15(bits):
    """CRC sequence of a bit list (section 3.1.1, 'CRC SEQUENCE'), as a 15-bit integer."""
    reg = 0
    for b in bits:
        nxt = b ^ (reg >> 14 & 1)
        reg = (reg << 1) & 0x7FFF
        if nxt:
            reg ^= CRC_POLY
    return reg


def stuff(bits):
    """Insert a complementary bit after five equal ones. Returns [(bit, is_stuff)]."""
    out, prev, run = [], None, 0
    for b in bits:
        out.append((b, False))
        run = run + 1 if b == prev else 1
        prev = b
        if run == 5:
            prev, run = b ^ 1, 1
            out.append((prev, True))
    return out


def _bits(value, n):
    return [value >> i & 1 for i in range(n - 1, -1, -1)]


def _value(bits):
    v = 0
    for b in bits:
        v = v << 1 | b
    return v


@dataclass(frozen=True)
class Frame:
    id: int
    data: bytes = b""
    ext: bool = False
    rtr: bool = False
    dlc: int | None = None            # default: len(data)

    def __post_init__(self):
        object.__setattr__(self, "data", bytes(self.data))
        if self.dlc is None:
            object.__setattr__(self, "dlc", len(self.data))
        assert 0 <= self.id < (1 << (29 if self.ext else 11)) and 0 <= self.dlc <= 15
        assert len(self.data) == (0 if self.rtr else min(self.dlc, 8)), "data length"

    def fields(self):
        """[(field name, bits)] from the start of frame to the CRC sequence, not stuffed."""
        rtr = int(self.rtr)
        if self.ext:
            f = [("sof", [DOM]), ("arb", _bits(self.id >> 18, 11) + [REC, REC]
                                  + _bits(self.id & 0x3FFFF, 18) + [rtr]),
                 ("ctl", [DOM, DOM] + _bits(self.dlc, 4))]
        else:
            f = [("sof", [DOM]), ("arb", _bits(self.id, 11) + [rtr]),
                 ("ctl", [DOM, DOM] + _bits(self.dlc, 4))]
        f.append(("data", [b for byte in self.data for b in _bits(byte, 8)]))
        f.append(("crc", _bits(crc15([b for _, bs in f for b in bs]), 15)))
        return f

    def wire(self):
        """[(bit, field name)] of the whole frame as its transmitter sends it, SOF to EOF."""
        names = [n for n, bs in self.fields() for _ in bs]
        out, i = [], -1
        for b, st in stuff([b for _, bs in self.fields() for b in bs]):
            i += not st
            out.append((b, names[i]))
        return out + [(REC, "crcdel"), (REC, "ack"), (REC, "ackdel")] + [(REC, "eof")] * 7

    def __str__(self):
        k = ("x" if self.ext else "s") + ("R" if self.rtr else "")
        return f"{self.id:X}{k}[{self.dlc}]{self.data.hex()}"


class _Parser:
    """Destuffs and parses the bits of one frame from its start of frame up to the end of the
    CRC sequence. push(bit) returns the field of that bit; raises StuffError."""

    class StuffError(Exception):
        pass

    def __init__(self):
        self.bits = []                 # without stuff bits
        self.raw = []
        self.run, self.prev = 0, None
        self.total = None              # number of bits up to the end of the CRC sequence
        self.ext = False

    def push(self, b):
        self.raw.append(b)
        if self.run == 5:
            if b == self.prev:
                raise self.StuffError()
            self.prev, self.run = b, 1
            return "stuff"
        self.run = self.run + 1 if b == self.prev else 1
        self.prev = b
        self.bits.append(b)
        n = len(self.bits)
        if n == 14:
            self.ext = bool(b)
        if n == (39 if self.ext else 19):
            dlc = _value(self.bits[-4:])
            rtr = self.bits[32] if self.ext else self.bits[12]
            self.total = n + (0 if rtr else 8 * min(dlc, 8)) + 15
        return self.field()

    def field(self):
        n = len(self.bits)
        if n == 1:
            return "sof"
        if n <= (33 if self.ext or n == 14 and self.bits[13] else 13):
            return "arb"
        if n <= (39 if self.ext else 19):
            return "ctl"
        return "crc" if n > self.total - 15 else "data"

    @property
    def done(self):
        """The CRC sequence is complete, including a stuff bit after it."""
        return self.total is not None and len(self.bits) == self.total and self.run != 5

    @property
    def crc_ok(self):
        return crc15(self.bits[:-15]) == _value(self.bits[-15:])

    def frame(self):
        b = self.bits
        if self.ext:
            return Frame(_value(b[1:12]) << 18 | _value(b[14:32]), _data(b[39:-15]), True,
                         bool(b[32]), _value(b[35:39]))
        return Frame(_value(b[1:12]), _data(b[19:-15]), False, bool(b[12]), _value(b[15:19]))


def _data(bits):
    return bytes(_value(bits[i:i + 8]) for i in range(0, len(bits), 8))


class CanNode:
    """A CAN controller. `drive` is the level it puts on the bus. Driven by CanBus."""

    def __init__(self, name, bit, offset=0.0, sample=0.75, sjw=0.25, delay=0, ack=True,
                 ack_from=0, crc_blind=False, start=0.0):
        self.name = name
        self.tb = bit * (1 + offset)
        self.sp, self.sjw = sample * self.tb, sjw * self.tb
        self.delay, self.ack, self.ack_from = delay, ack, ack_from
        self.crc_blind = crc_blind
        self.drive = REC
        self.level = REC                # bus level as this node sees it
        self.queue = []                 # frames to send: (frame, not before time)
        self.phases = []                # bit boundaries asked for by send_exact
        self.corrupt = []               # faults for the next frames this node sends
        self.received = []              # (time of the 6th EOF bit, Frame)
        self.sent = []                  # (time of the end of frame, Frame)
        self.log = []                   # (time, event text): errors, lost arbitration, ...
        self.tec = self.rec = 0
        self.bus_off = False
        # bit timing
        self.t_bit = float(start)       # start of the current bit
        self.sampled = False            # the current bit has been sampled
        self.synced = False             # one synchronization per bit
        self.last_sample = REC
        # protocol state
        self.state, self.count = "integrate", 0
        self.p = None                   # parser of the current frame
        self.tx = None                  # wire bits while we are the transmitter
        self.txi = 0
        self.next_drive = REC
        self.jams = []                  # [(field, index in it, n bits, level, frame number)]
        self.sofs = 0                   # starts of frame seen
        self.jam_left, self.jam_level = 0, REC
        self.field_count = {}
        self.suspend = 0
        self.expected = None            # level we drive in the current bit, if we compare it

    # ---- public ------------------------------------------------------------------------
    def send(self, *frames, at=0):
        """Queue frames; each starts on the first own bit boundary after `at` with a free bus."""
        for f in frames:
            self.queue.append((f, at))

    def send_exact(self, frame, at):
        """The start bit begins at exactly this cycle, if the bus is free then: the node's bit
        clock, which nobody sees on an idle bus, is shifted to have a boundary there."""
        self.queue.append((frame, at - self.tb / 2))
        self.phases.append(at)

    def jam(self, fld, index=0, n=1, level=DOM, frame=None):
        """Fault: during the next frame that has it, drive `level` for n bits, starting with
        bit `index` of field `fld` ('arb', 'ctl', 'data', 'crc' (stuff bits count, and in the
        last three not the first bit), 'crcdel', 'ack', 'ackdel', 'eof', 'int'). frame: only in
        the start of frame with this number (0 = the first one this node sees)."""
        assert index or fld not in ("ctl", "data", "crc")
        self.jams.append((fld, index, n, level, frame))

    def _jam_now(self, fld, index):
        for j in list(self.jams):
            if j[0] == fld and j[1] == index and j[4] in (None, self.sofs - 1):
                self.jams.remove(j)
                self.jam_left, self.jam_level = j[2], j[3]
                return

    @property
    def passive(self):
        return self.tec > 127 or self.rec > 127

    # ---- bit timing ----------------------------------------------------------------------
    @property
    def next_t(self):
        return self.t_bit + (self.tb if self.sampled else self.sp)

    def run(self, t):
        """The node's clock has reached time t == next_t: a sample point or a new bit."""
        if self.sampled:                                        # start of the next bit
            self.t_bit += self.tb
            self.sampled = self.synced = False
            self._bit_start()
            while self.phases and self.phases[0] < self.t_bit + self.tb:
                self.phases.pop(0)                              # too late for that one
            if self.phases and self.state == "idle" and self.drive == REC and \
                    self.phases[0] < self.t_bit + 4 * self.tb:
                self.t_bit += (self.phases.pop(0) - self.t_bit) % self.tb
        else:
            self.sampled = True
            self.synced = False
            self.last_sample = self.level
            self._sample(t, self.level)

    def edge(self, t, level):
        """The bus level this node sees changes at time t."""
        self.level = level
        if level == REC or self.last_sample == DOM or self.synced:
            return
        self.synced = True
        if self.state == "idle" or (self.state == "int" and self.count == 2):
            if self.drive == REC:                               # else: our own start bit
                self.t_bit = float(t)                           # hard synchronization
                self.sampled = False
                self.next_drive = REC                           # an own start would be late
            return
        if self.sampled:                                        # early edge: shorten
            self.t_bit -= min(self.t_bit + self.tb - t, self.sjw)
        elif self.drive == REC:                                 # late edge: lengthen
            self.t_bit += min(t - self.t_bit, self.sjw)

    # ---- one bit ----------------------------------------------------------------------------
    def _bit_start(self):
        d, self.next_drive = self.next_drive, REC
        if self.jam_left:
            self.jam_left -= 1
            d = self.jam_level
        self.drive = d

    def _set_next(self, level):
        self.next_drive = level

    def _start_frame(self, joined):
        """Become transmitter: next bit is SOF, or the first ID bit if `joined`."""
        f, _ = self.queue[0]
        self.tx = [b for b, _ in f.wire()]
        self.tx_fields = [n for _, n in f.wire()]
        self.tx_frame = f
        if self.corrupt:
            c = self.corrupt.pop(0)
            if c:
                self.tx = [c.get(i, b) for i, b in enumerate(self.tx)]
        self.txi = 1 if joined else 0
        self._set_next(self.tx[self.txi])

    def _want_send(self, t):
        return bool(self.queue) and self.queue[0][1] <= t and not self.bus_off

    def _error(self, t, kind):
        tx = self.tx is not None
        self.log.append((t, f"{kind} error" + (" (transmitter)" if tx else "")))
        if tx:
            if not (kind == "ack" and self.passive):
                self.tec += 8
        elif self.ack:
            self.rec += 1
        self.tx = None
        self.state, self.count = "flag", 0
        self.flag_level = REC if self.passive or not self.ack else DOM
        self.was_tx = tx
        if self.tec > 255:
            self.bus_off = True
            self.log.append((t, "bus off"))
            self.state, self.count = "off", 0
            return
        self._set_next(self.flag_level)

    def _enter(self, state):
        self.state, self.count = state, 0

    def _check_jam(self, fld):
        """Called with the field of the bit just sampled: a jam starts with the next bit."""
        n = self.field_count[fld] = self.field_count.get(fld, 0) + 1
        self._jam_now(fld, n)

    def _next_field(self, fld):
        """The next bit is the first one of field fld."""
        self._jam_now(fld, 0)

    def _sample(self, t, b):
        s = self.state
        if s == "integrate":
            self.count = self.count + 1 if b else 0
            if self.count >= 11:
                self._enter("idle")
        elif s == "off":                                        # recovery: 128 x 11 bits
            self.count = self.count + 1 if b else 0
        elif s == "idle":
            if b == DOM:
                self._sof(t)
            elif self.suspend:
                self.suspend -= 1
            if self.state == "idle" and not self.suspend and self._want_send(t):
                self._start_frame(False)
        elif s == "frame":
            self._frame_bit(t, b)
        elif s == "crcdel":
            if self._own_mismatch(t, b):
                return
            if b == DOM:
                return self._error(t, "form")
            self._enter("ack")
            if self.tx is None and self.crc_ok and self.ack and t >= self.ack_from:
                self._set_next(DOM)
            self._next_field("ack")
        elif s == "ack":
            if self.tx is not None and b == REC:
                return self._error(t, "ack")
            self._enter("ackdel")
            self._next_field("ackdel")
        elif s == "ackdel":
            if b == DOM:
                return self._error(t, "form")
            if self.tx is None and not self.crc_ok:
                return self._error(t, "crc")
            self._enter("eof")
            self._next_field("eof")
        elif s == "eof":
            self.count += 1
            self._check_jam("eof")
            if b == DOM and (self.count < 7 or self.tx is not None):
                return self._error(t, "form")
            if self.count == 6 and self.tx is None:
                self.received.append((t, self.p.frame()))
                if self.rec:
                    self.rec = 120 if self.rec > 127 else self.rec - 1
            if self.count == 7:
                if self.tx is not None:
                    self.sent.append((t, self.tx_frame))
                    self.queue.pop(0)
                    self.tec -= self.tec > 0
                self.was_tx = self.tx is not None
                self.tx = None
                if b == DOM:
                    return self._overload(t)
                self._enter("int")
                self._next_field("int")
        elif s == "int":
            self.count += 1
            if b == DOM:
                if self.count == 3:
                    return self._sof(t)
                return self._overload(t)
            self._check_jam("int")
            if self.count == 3:
                self._enter("idle")
                self.suspend = 8 if self.passive and self.was_tx else 0
                if not self.suspend and self._want_send(t):
                    self._start_frame(False)
        elif s == "flag":                                       # own error or overload flag
            self.count += 1
            if self.flag_level == DOM:
                if b == REC:
                    self.log.append((t, "bit error in the own flag"))
                if self.count == 6:
                    self._enter("delim")
                    self.after_flag = True
                else:
                    self._set_next(DOM)
            else:                                               # passive: 6 equal bits
                if self.count > 1 and b != self.flag_prev:
                    self.count = 1
                self.flag_prev = b
                if self.count == 6:
                    self._enter("delim")
                    self.after_flag = True
        elif s == "delim":                                      # 8 recessive bits
            if self.after_flag and b == DOM and self.count == 0 and not self.was_tx \
                    and self.ack and self.flag_level == DOM and not self.ovl:
                self.rec += 8
            self.after_flag = False
            if b == REC:
                self.count += 1
                if self.count == 8:
                    self.ovl = False
                    self._enter("int")
                    self._next_field("int")
            elif self.count:                                    # dominant inside: form error
                return self._error(t, "form") if self.count < 7 else self._overload(t)

    ovl = False
    was_tx = False

    def _overload(self, t):
        self.log.append((t, "overload"))
        self.tx = None
        self.state, self.count, self.ovl = "flag", 0, True
        self.flag_level = DOM if self.ack else REC
        self._set_next(self.flag_level)

    def _sof(self, t):
        self.p = _Parser()
        self.p.push(DOM)
        self.sofs += 1
        self.field_count = {}
        self.state = "frame"
        self._next_field("arb")
        if self.tx is not None:                                 # our own start of frame
            self.txi = 1
            self._set_next(self.tx[1])
        elif self._want_send(t):                                # join the arbitration
            self._start_frame(True)

    def _own_mismatch(self, t, b):
        """Transmitter: compare the bus with what we sent. True if that ends the frame."""
        if self.tx is None:
            return False
        want = self.tx[self.txi]
        if b != want:
            if self.tx_fields[self.txi] == "arb" and want == REC:
                self.log.append((t, "lost arbitration"))
                self.tx = None
                return False
            self._error(t, "bit")
            return True
        self.txi += 1
        self._set_next(self.tx[self.txi])
        return False

    def _frame_bit(self, t, b):
        if self._own_mismatch(t, b):
            return
        try:
            f = self.p.push(b)
        except _Parser.StuffError:
            return self._error(t, "stuff")
        self._check_jam(self.p.field() if f == "stuff" else f)
        if self.p.done:
            self.crc_ok = self.p.crc_ok or self.crc_blind
            self._enter("crcdel")
            self._next_field("crcdel")


@dataclass
class BusFrame:
    """One start of frame on the bus and what became of it (CanMonitor.frames)."""
    t: float                            # cycle of the falling edge
    by_chip: bool = False               # the chip was the (last remaining) transmitter
    chip_lost: bool = False             # the chip took part and lost the arbitration
    frame: Frame | None = None          # parsed frame (None if it broke off before the CRC)
    acked: bool = False
    chip_acked: bool = False
    error: str | None = None            # "stuff", "crc", "form", "bit", "ack"
    ok: bool = False                    # complete and acknowledged
    t_end: float | None = None          # end of the last EOF bit
    raw: list = field(default_factory=list)


class CanMonitor(CanNode):
    """Listens with the exact bit time and checks the chip (see the module docstring)."""

    def __init__(self, bit, tol=0, ack_tol=0.1, flag_tol=0.15, join_tol=4, chip_from=None):
        super().__init__("monitor", bit, sample=0.7, ack=False)
        self.bit = bit
        self.tol, self.ack_tol, self.join_tol = tol, ack_tol * bit, join_tol
        self.flag_tol = flag_tol * bit
        self.violations = []            # (time, text)
        self.frames = []
        self.chip = REC
        self.chip_edges = []            # (time, level) of TXD
        self.chip_tec = self.chip_rec = 0        # its error counters
        self.off_t = None               # when it went bus off
        self.chip_from = chip_from      # it must ACK and flag errors from this cycle on
        self.cur = None
        self.flag_due = 0               # bits of the chip's error flag still to come
        self.quiet_ok = False           # the chip is allowed to be in an error flag
        self.free_t = 0.0               # first cycle at which a new frame may start
        self.ack_starts = []            # chip ACK start minus the true bit boundary
        self.flag_starts = []           # the same for its error flags
        self.joins = []                 # first own edge in a joined frame minus the boundary
        self.grid = None
        self._pulse = None
        self.sof_t = None

    @property
    def chip_passive(self):
        return self.chip_tec > 127 or self.chip_rec > 127

    def bad(self, t, text):
        self.violations.append((round(t), text))

    # every change of the chip's TXD
    def chip_edge(self, t, level):
        self.chip_edges.append((t, level))
        self.chip = level
        c = self.cur
        if level == DOM:
            self._pulse = t
            if self.off_t is not None:
                if t < self.off_t + 128 * 11 * self.bit:
                    self.bad(t, "drives the bus while it is bus off")
                self.off_t, self.chip_tec, self.chip_rec = None, 0, 0
            if self.state == "integrate":
                return
            if self.state in ("idle", "int") and self.level_bus == REC and \
                    t < self.free_t - self.tol - 1:
                self.bad(t, f"starts a frame {self.free_t - t:.0f} cycles before the bus is "
                            "free")
        in_sof = c is not None and t < c.t + self.bit - self.join_tol
        if self.state in ("frame", "crcdel") and not in_sof:
            grid, tol = (c.t, self.join_tol) if self.grid is None else (self.grid, self.tol)
            off = (t - grid + self.bit / 2) % self.bit - self.bit / 2
            if abs(off) > tol:
                self.bad(t, f"TXD edge {off:.0f} cycles off its bit grid")
            if self.grid is None:
                self.grid = t
                self.joins.append(off)
        if level == REC and self._pulse is not None:
            w = t - self._pulse
            in_sof = c is not None and t <= c.t + self.bit + self.join_tol
            if w < self.bit - self.tol and not in_sof:
                self.bad(t, f"dominant pulse of {w} cycles, shorter than a bit")
            self.last_pulse = (self._pulse, w)

    def edge(self, t, level):
        self.level_bus = level
        was = self.state, self.count
        if level == DOM and self.chip == DOM and self._pulse == t and not (
                was[0] == "idle" or was == ("int", 2) or
                was[0] == "frame" and self.cur.by_chip):
            self.level = level          # the chip's ACK or error flag: do not follow it, it
            return                      # is measured against the sender's bits
        super().edge(t, level)
        if level == DOM and (was[0] == "idle" or was == ("int", 2)) and self.sof_t is None:
            self.sof_t = t

    level_bus = REC

    def _sof(self, t):
        t0 = self.sof_t if self.sof_t is not None else self.t_bit
        self.sof_t = None
        self.cur = BusFrame(t0)
        self.frames.append(self.cur)
        self.lost = False
        self.cur.by_chip = self.chip == DOM
        # the chip's bit grid: its own start of frame if that was the first edge, else unknown
        # until its first edge after the start bit
        self.grid = t0 if (t0, DOM) in self.chip_edges[-2:] else None
        super()._sof(t)

    def _sample(self, t, b):
        s, c, chip = self.state, self.cur, self.chip
        n = self.count
        if s == "idle" and b == REC:
            self.sof_t = None                                   # that was a glitch
        active = self.off_t is None and self.chip_from is not None and t >= self.chip_from
        if self.flag_due:                                       # an error flag of the chip
            if chip != DOM:
                self.bad(t, f"error flag missing or too short ({self.flag_due} of 6 bits "
                            "missing)")
                self.flag_due = 0
            else:
                if self.flag_due == 6 and self._pulse is not None and \
                        self._pulse > self.t_bit - self.bit / 2:
                    off = self._pulse - self.t_bit
                    self.flag_starts.append(off)
                    if abs(off) > self.flag_tol:
                        self.bad(t, f"error flag starts {off:.0f} cycles off the bit boundary")
                self.flag_due -= 1
        elif chip == DOM and s in ("flag", "delim", "eof", "ackdel", "integrate"):
            self.bad(t, f"dominant in state '{s}' without a reason")
        elif chip == DOM and s == "int" and n < 2:
            self.bad(t, "dominant in the intermission")
        if s in ("frame", "crcdel") and c is not None and c.error is None:
            self._role(t, b, chip, s)
        elif s == "ack":
            if c.by_chip:
                if not self.crc_ok:                             # (nobody ACKs it: it ends here)
                    self.bad(t, "sent a frame with a wrong CRC")
                if chip == DOM:
                    self.bad(t, "drives the ACK slot of its own frame")
            elif active and self.crc_ok and chip == REC:
                self.bad(t, "no ACK for a good frame")
            elif not self.crc_ok and chip == DOM:
                self.bad(t, "ACK for a frame with a wrong CRC")
            if chip == DOM and not c.by_chip:
                c.chip_acked = True
                off = self._pulse - self.t_bit
                self.ack_starts.append(off)
                if abs(off) > self.ack_tol:
                    self.bad(t, f"ACK starts {off:.0f} cycles off the bit boundary")
            c.acked = b == DOM
        before = len(self.log)
        super()._sample(t, b)
        if s in ("frame", "crcdel") and self.state in ("ack", "crcdel") and c.frame is None \
                and self.p.done:
            c.frame = self.p.frame()
            c.raw = list(self.p.raw)
        if s == "eof" and n == 6 and c.error is None:
            if b == DOM and c.by_chip:                          # (only its sender minds)
                self._chip_error(t, "form", active)
            else:
                c.ok = True
                c.t_end = self.t_bit + self.tb
                self.free_t = c.t_end + (11 if c.by_chip and self.chip_passive else 3) * self.bit
                if c.by_chip:
                    self.chip_tec -= self.chip_tec > 0
                elif active and self.chip_rec:
                    self.chip_rec = 120 if self.chip_rec > 127 else self.chip_rec - 1
        if s in ("ack",) and c.by_chip and b == REC and c.error is None:
            self._chip_error(t, "ack", active)                  # the listener would go on
        if len(self.log) > before and "error" in self.log[-1][1]:
            kind = self.log[-1][1].split()[0]
            if s not in ("flag", "delim"):
                self._chip_error(t, kind, active)
        if s == "delim" and self.state == "int":
            self.free_t = self.t_bit + self.tb + 3 * self.bit
            if c is not None and c.by_chip and self.chip_passive:
                self.free_t += 8 * self.bit

    def _role(self, t, b, chip, s):
        """Bits of a frame up to the CRC delimiter: is the chip the transmitter?"""
        c = self.cur
        nbits = len(self.p.bits)
        arb = s == "frame" and (nbits < 13 or (nbits < 33 and (nbits == 13 or self.p.ext)))
        if chip == DOM and self.lost:
            self.bad(t, "drives the bus after losing the arbitration" if c.chip_lost
                     else "drives a bit of another node's frame")
            return
        if chip == DOM and not c.by_chip:
            c.by_chip = True                                    # it takes part
        if chip == REC and b == DOM and not self.lost:          # (nbits: before this bit)
            if arb:
                self.lost = True
                if c.by_chip:
                    c.by_chip, c.chip_lost = False, True
            elif c.by_chip:                                     # overwritten: a bit error
                self._chip_error(t, "bit", True)

    def _chip_error(self, t, kind, active):
        """An error the chip has to answer with an error flag, starting with the next bit."""
        c = self.cur
        if c is None or c.error is not None:
            return
        c.error = kind
        c.t_end = self.t_bit + self.tb
        if self.state not in ("flag",):
            self.state, self.count = "flag", 0
            self.flag_level = REC
        if c.by_chip and (kind in ("stuff", "crc") or kind == "form" and self.chip == DOM):
            self.bad(t, f"sent a frame with a {kind} error")
        if not active:
            return
        if not self.chip_passive:
            self.flag_due = 6
        if not c.by_chip:
            self.chip_rec += 1
        elif kind != "ack" or not self.chip_passive:
            self.chip_tec += 8
            if self.chip_tec > 255:
                self.off_t = t


class CanBus:
    """Nodes, the monitor and the chip on one wired-AND bus."""

    def __init__(self, bit, monitor=True, chip_delay=0, **mon):
        """chip_delay: cycles from a change of the bus to the chip's RXD (the loop delay of the
        chip's own transceiver)."""
        self.bit = bit
        self.chip_delay = chip_delay
        self.rxd = REC
        self.nodes = []
        self.monitor = CanMonitor(bit, **mon) if monitor else None
        self.level = REC
        self.chip = REC
        self.now = 0
        self.edges = [(0, REC)]                                 # bus level changes
        self.pending = []                                       # (time, node, level)
        self._wake = 0
        self.glitches = []              # disturbances: [(start, cycles)] of dominant level
        self.glitched = 0               # ... that are over

    def node(self, name, **kw):
        n = CanNode(name, self.bit, start=self.now, **kw)
        self.nodes.append(n)
        return n

    def _all(self):
        return self.nodes + ([self.monitor] if self.monitor else [])

    @property
    def next_t(self):
        t = min([n.next_t for n in self._all()], default=self.now + 1000)
        if self.glitches:
            g = self.glitches[0]
            t = min(t, g[0] if self.now < g[0] else sum(g))
        return min(t, self.pending[0][0]) if self.pending else t

    def _resolve(self, t):
        lv = self.chip
        for n in self.nodes:
            lv &= n.drive
        if self.glitches:
            while self.glitches and t >= sum(self.glitches[0]):
                self.glitches.pop(0)
                self.glitched += 1
            if self.glitches and t >= self.glitches[0][0]:
                lv = DOM
        if lv != self.level:
            self.level = lv
            self.edges.append((t, lv))
            for n in self._all():
                self.pending.append((t + n.delay, n, lv))
            if self.chip_delay:
                self.pending.append((t + self.chip_delay, None, lv))
            else:
                self.rxd = lv
            self.pending.sort(key=lambda e: e[0])

    def _deliver(self, t):
        while self.pending and self.pending[0][0] <= t:
            te, n, lv = self.pending.pop(0)
            if n is None:
                self.rxd = lv
            else:
                n.edge(te, lv)

    def advance(self, t, chip):
        """The chip's TXD has level `chip` from cycle t on. Returns its RXD level in cycle t."""
        if chip == self.chip and t < self._wake:
            return self.rxd
        while True:                                             # events before or at t
            self._deliver(min(t, self.next_t))
            due = [n for n in self._all() if n.next_t <= t]
            if not due:
                if self.glitches:
                    self._resolve(t)
                    self._deliver(t)
                break
            n = min(due, key=lambda n: n.next_t)
            tn = n.next_t
            n.run(tn)
            self._resolve(int(tn) if tn == int(tn) else int(tn) + 1)
        if chip != self.chip:
            self.chip = chip
            if self.monitor:
                self.monitor.chip_edge(t, chip)
            self._resolve(t)
            self._deliver(t)
        self.now = t
        self._wake = self.next_t
        return self.rxd
