"""CAN test cases for sw/examples/can_node.c (sw/lib/can.c), shared by the fast ISS tests
(model/tests/test_can_iss.py) and the full-chip RTL tests (test/test_can.py).

A case sets the program's parameters and builds the bus (test/models/can_bus.py); a runner
(ISS or RTL) runs it and returns a Run with the chip's data memory and the bus; the case then
checks both. Three independent views are compared for every frame: the chip's own results, the
reference nodes and monitor of the bus model, and sigrok's `can` decoder on the recorded bus.
"""
import os
import random
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "model")]

from metronome.elf import symbol  # noqa: E402
from metronome.iss import DMEM_BASE  # noqa: E402
from models.can_bus import CanBus, Frame, crc15, stuff  # noqa: E402
from sigrok_decode import PinRecorder, decode  # noqa: E402

TXD, RXD = 7, 6                        # uio pins
REAL_NS = 16.666667
F_CLK = 60_000_000
RATE = {480: "125k", 240: "250k", 120: "500k", 60: "1M"}
OK, ERR_BIT, ERR_ACK, ERR_STUFF, ERR_CRC, ERR_FORM, ERR_LATE, BUS_OFF = range(8)
READY = 4000                           # cycles after the start by which the chip listens

# struct can_t (sw/include/can.h), as words
CAN_T = ("tab " * 16 + "r t period s sjw neg_sjw to_next idle free_at sending mine "
         "head tail received overruns sent arb_lost "
         "err0 err_bit err_ack err_stuff err_crc err_form err_late err7 "
         "tec rec passive hold").split()


class Case:
    """Parameters of one run. tx: frames the chip sends, [Frame or (Frame, not before cycle)].
    build(bus): adds the other nodes. The run ends when the program is done and the bus has
    been quiet for a while."""

    def __init__(self, name, P, tx=(), n_rx=0, build=None, bus=None, bits=0, **settings):
        self.name, self.P = name, P
        self.tx = [t if isinstance(t, tuple) else (t, 0) for t in tx]
        self.n_rx = n_rx
        assert len(self.tx) <= 16 and n_rx <= 32, "more than tx[] or rx[] of can_node.c holds"
        self.settings = dict(settings, period=P, n_tx=len(self.tx), n_rx=n_rx)
        kw = {"chip_from": READY}
        kw.update(bus or {})
        self.bus = CanBus(P, **kw)
        self.nodes = build(self.bus) if build else None
        # budget: every frame at most 170 bits with intermission, plus what the case asks for
        n = len(self.tx) + sum(len(x.queue) for x in self.bus.nodes)
        self.max_cycles = READY + (170 * n + 60 + bits) * P + 12_000 * len(self.tx)

    def writes(self):
        """[(symbol, byte offset, bytes)] to put into data memory before the start."""
        out = [(k, 0, (v & 0xFFFFFFFF).to_bytes(4, "little")) for k, v in self.settings.items()]
        for i, (f, at) in enumerate(self.tx):
            raw = f.id.to_bytes(4, "little") + bytes([f.ext, f.rtr, f.dlc, 0])
            out.append(("tx", 16 * i, raw + f.data.ljust(8, b"\0")))
            out.append(("tx_at", 4 * i, at.to_bytes(4, "little")))
        return out


class Run:
    """What is left after a run: data memory image, bus, last cycle."""

    def __init__(self, case, elf, dmem, cycles):
        self.case, self.elf, self.dmem, self.cycles = case, elf, dmem, cycles
        self.bus, self.mon = case.bus, case.bus.monitor
        self.can = {n: self.word("can", i) for i, n in enumerate(CAN_T)}

    def word(self, name, i=0):
        a = symbol(self.elf, name) - DMEM_BASE + 4 * i
        return int.from_bytes(self.dmem[a:a + 4], "little")

    @property
    def tx_res(self):
        return [self.word("tx_res", i) for i in range(len(self.case.tx))]

    @property
    def rx(self):
        a, out = symbol(self.elf, "rx") - DMEM_BASE, []
        for i in range(self.word("rx_n")):
            r = self.dmem[a + 16 * i:a + 16 * i + 16]
            ext, rtr, dlc = r[4], r[5], r[6]
            n = 0 if rtr else min(dlc, 8)
            assert not any(r[8 + n:]), "bytes after the data are not zero"
            out.append(Frame(int.from_bytes(r[:4], "little"), r[8:8 + n], bool(ext), bool(rtr),
                             dlc))
        return out


# ------------------------------------------------------------------------------ checks

def no_violations(run):
    assert not run.mon.violations, run.mon.violations[:6]
    assert run.word("done") == 0x600D, "the program did not finish"


def chip_errors(run):
    """The chip's non-zero error counters."""
    return {k: v for k, v in run.can.items() if k.startswith("err") and v}


def clean(run):
    """No error of any kind on the bus, in the chip or in a reference node."""
    no_violations(run)
    assert chip_errors(run) == {} and run.can["tec"] == run.can["rec"] == 0, run.can
    assert run.can["overruns"] == 0
    for n in run.bus.nodes:
        bad = [e for e in n.log if "error" in e[1] or "overload" in e[1]]
        assert not bad, (n.name, bad[:4])
    assert all(f.ok for f in run.mon.frames), [str(f.frame) for f in run.mon.frames if not f.ok]
    assert all(r == OK for r in run.tx_res), run.tx_res
    assert run.can["sent"] == len(run.case.tx)


def exchange(run, node_frames=()):
    """Everything sent arrived: the chip got every frame of the other nodes, each reference
    node every frame of the chip and of the others, in the order they were on the bus."""
    on_bus = [f.frame for f in run.mon.frames if f.ok]
    chip = [f.frame for f in run.mon.frames if f.ok and f.by_chip]
    assert chip == [f for f, _ in run.case.tx], "the chip's frames, in order"
    others = [f.frame for f in run.mon.frames if f.ok and not f.by_chip]
    assert run.rx == others, "frames received by the chip"
    assert run.can["received"] == len(others)
    assert all(f.chip_acked for f in run.mon.frames if f.ok and not f.by_chip)
    for n in run.bus.nodes:
        sent = [f for _, f in n.sent]
        got = [f for _, f in n.received]
        assert not n.queue, f"node {n.name} still has frames to send"
        rest = list(on_bus)
        for f in sent:
            rest.remove(f)
        assert sorted(map(str, got)) == sorted(map(str, rest)), f"frames received by {n.name}"
    assert sorted(map(str, others)) == sorted(str(f) for n in run.bus.nodes for _, f in n.sent)


SIGROK = "sof:id:full-id:ide:rtr:dlc:data:crc-sequence:ack-slot:eof:warnings"


def sigrok_frames(vcd, P):
    """Decode a recorded bus with sigrok's can decoder: [(Frame without data length checks as
    a dict, start sample)]."""
    anns = decode(vcd, "can", {"can_rx": "can"},
                  {"nominal_bitrate": round(1e9 / REAL_NS / P), "sample_point": "70.0"}, SIGROK)
    out = []
    for a in sorted(anns, key=lambda a: (a.start, a.end)):
        t = a.text
        if t == "Start of frame":
            out.append({"start": a.start, "data": {}, "warn": []})
            continue
        f = out[-1]
        for rx, key, conv in ((r"Identifier: \d+ \(0x([0-9a-f]+)\)", "id", lambda s: int(s, 16)),
                              (r"Full Identifier: \d+ \(0x([0-9a-f]+)\)", "full",
                               lambda s: int(s, 16)),
                              (r"Identifier extension bit: (\w+) frame", "ide", str),
                              (r"Remote transmission request: (\w+) frame", "rtr", str),
                              (r"Data length code: (\d+)", "dlc", int),
                              (r"CRC-15 sequence: 0x([0-9a-f]+)", "crc", lambda s: int(s, 16)),
                              (r"ACK slot: (\w+)", "ack", str), (r"(End of frame)", "eof", str)):
            m = re.fullmatch(rx, t)
            if m:
                f[key] = conv(m.group(1))
                break
        else:
            m = re.fullmatch(r"Data byte (\d+): 0x([0-9a-f]+)", t)
            if m:
                f["data"][int(m.group(1))] = int(m.group(2), 16)
            else:
                f["warn"].append(t)
    return out


def record(run, path):
    """The recorded bus as a VCD for sigrok.

    If every frame is one the decoder supports, this is the plain recording. The decoder
    (libsigrokdecode 0.5.3) has no error frames, expects data bytes after a remote frame's DLC,
    and takes DLC 9..15 as CAN FD lengths; it then loses track of the frames that follow. For
    runs with such frames (or with glitches between frames) the copy holds each complete frame
    with its original edges, but moved
    apart (after 700 recessive bits) and without the broken-off frames in between."""
    P, edges, frames = run.case.P, run.bus.edges, [f for f in run.mon.frames if f.ok]
    rec = PinRecorder(["can"], clock_period_ns=REAL_NS)
    plain = len(frames) == len(run.mon.frames) and not run.bus.glitched and \
        not any(e[1] == "overload" for e in run.mon.log) and \
        all(not (f.frame.rtr and f.frame.dlc) and f.frame.dlc <= 8 for f in frames)
    end = run.cycles
    if plain:
        for t, lv in edges:
            rec.record(int(t), {"can": lv})
    else:
        at = 20 * P
        rec.record(0, {"can": 1})
        for f in frames:
            rec.record(at, {"can": 0})
            for t, lv in edges:             # (the last EOF bit may belong to an overload flag)
                if f.t < t < f.t_end - 1.1 * P:
                    rec.record(int(at + t - f.t), {"can": lv})
            at += int(f.t_end - f.t) + 700 * P
        end = at
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return rec.write_vcd(path, end_cycle=int(end))


def sigrok(run, vcd_dir):
    """sigrok must see exactly the frames the monitor saw, field by field, each one ACKed,
    with the CRC computed here from the fields, and give no warning."""
    vcd = record(run, os.path.join(vcd_dir, f"can_{run.case.name}_{RATE[run.case.P]}.vcd"))
    want = [f.frame for f in run.mon.frames if f.ok]
    got = sigrok_frames(vcd, run.case.P)
    assert len(got) == len(want), (len(got), len(want))
    for g, w in zip(got, want):
        assert g["ide"] == ("extended" if w.ext else "standard"), (g, str(w))
        assert (g["full"] if w.ext else g["id"]) == w.id, (g, str(w))
        assert g["rtr"] == ("remote" if w.rtr else "data") and g["dlc"] == w.dlc, (g, str(w))
        if w.dlc > 8 or (w.rtr and w.dlc):
            continue                                            # see record()
        assert bytes(v for _, v in sorted(g["data"].items())) == w.data, (g, str(w))
        bits = [b for _, bs in w.fields()[:-1] for b in bs]
        assert g["crc"] == crc15(bits) and g["ack"] == "ACK" and "eof" in g, (g, str(w))
        assert not g["warn"], (g, str(w))
    return len(got)


# ------------------------------------------------------------------------------- frames

def rand_frame(rng, rtr=0.15, ext=0.5):
    e, r = rng.random() < ext, rng.random() < rtr
    # (sigrok, like the CAN 2.0 text, does not allow identifiers with bits 10..4 all recessive)
    i = rng.randrange(0x7F0) << 18 | rng.randrange(1 << 18) if e else rng.randrange(0x7F0)
    n = rng.randrange(9)
    data = bytes(rng.choice((0, 0xFF, rng.randrange(256))) for _ in range(n))
    return Frame(i, b"" if r else data, e, r, n)


def all_types():
    """Every frame format with every data length, and remote frames."""
    pat = bytes([0xA5, 0x3C, 0x00, 0xFF, 0x81, 0x7E, 0x12, 0xED])
    out = [Frame(0x100 + 37 * n, pat[:n]) for n in range(9)]
    out += [Frame(0x0F0F0F0 + 0x111111 * n, pat[8 - n:], True) for n in range(9)]
    out += [Frame(0x2AA, rtr=True), Frame(0x155, rtr=True, dlc=8),
            Frame(0x1555AAAA & 0x1FFFFFFF, ext=True, rtr=True),
            Frame(0x0ABCDEF, ext=True, rtr=True, dlc=3), Frame(0x321, pat, dlc=9),
            Frame(0x0123456, pat, True, dlc=15)]
    return out


def stuffing():
    """Frames with as many stuff bits as possible, long runs of equal bits, and a stuff bit
    right after the CRC sequence."""
    out = [Frame(0x000, bytes(8)), Frame(0x7EF, b"\xff" * 8), Frame(0, bytes(8), True),
           Frame(0x1FBFFFFF, b"\xff" * 8, True), Frame(0x078, b"\x3c\x3c\x3c\x3c\x3c\x3c\x3c\x3c"),
           Frame(0x07C, bytes([0x1E, 0x1E, 0x1E, 0x1E, 0x1E, 0x1E, 0x1E, 0x1E]))]
    # worst case found by a search: most stuff bits, and a stuff bit after the last CRC bit
    rng = random.Random(7)
    best, tail = None, []
    for _ in range(3000):
        f = Frame(rng.choice((0x078, 0x07C, 0x0F8, 0x787)), bytes(rng.choice(
            (0x0F, 0x87, 0xC3, 0xE1, 0xF0, 0x78, 0x3C, 0x1E)) for _ in range(8)))
        w = f.wire()
        if best is None or len(w) > len(best.wire()):
            best = f
        bits = [b for _, bs in f.fields() for b in bs]
        if len(tail) < 2 and len(set(bits[-5:])) == 1 and \
                w[-11][0] != w[-12][0] == w[-13][0] == w[-14][0] == w[-15][0] == w[-16][0] \
                and all(w[-11][0] != x.wire()[-11][0] for x in tail):
            tail.append(f)                                      # w[-11]: before the delimiter
    assert len(tail) == 2
    return out + [best] + tail


# ------------------------------------------------------------------------------- cases

def one_node(**kw):
    return lambda bus: bus.node("a", **kw)


def case_send(P, frames, name="send"):
    """The chip sends, one node receives and ACKs."""
    return Case(name, P, tx=frames, build=one_node())


def case_receive(P, frames, name="recv", offset=0.0, **kw):
    """One node sends back to back, the chip receives and is the only one to ACK."""
    return Case(name, P, n_rx=len(frames), bits=20, **kw,
                build=lambda bus: bus.node("a", offset=offset).send(*frames, at=READY))


def check_exchange(run, vcd_dir=None):
    clean(run)
    exchange(run)
    return sigrok(run, vcd_dir) if vcd_dir else None


# ---- two or more senders

def case_mixed(P, seed, n_chip=12, n_node=8, offsets=(0.0, 0.0), rate=1.0, **kw):
    """Random frames both ways: the chip and two nodes send whenever they like."""
    rng = random.Random(seed)
    span = int(140 * P * (n_chip + 2 * n_node) * rate)
    tx = sorted((READY + rng.randrange(span) for _ in range(n_chip)))
    used = set()

    def frame():                        # every identifier once: no two nodes send the same
        while True:
            f = rand_frame(rng)
            if (f.id, f.ext) not in used:
                used.add((f.id, f.ext))
                return f

    def build(bus):
        for name, off in zip("ab", offsets):
            n = bus.node(name, offset=off, sample=rng.choice((0.7, 0.75, 0.8, 0.875)))
            for t in sorted(READY + rng.randrange(span) for _ in range(n_node)):
                n.send(frame(), at=t)
    return Case(f"mixed{seed}", P, tx=[(frame(), t) for t in tx], n_rx=2 * n_node, build=build,
                bits=int(span / P), **kw)


def with_delay(case, cycles):
    """The chip's transceiver has a loop delay (TXD to RXD) of this many cycles. All the chip
    does in answer to an edge (its ACK, its error flag, joining a start of frame) comes later by
    this much on the bus, and the monitor allows exactly that much more."""
    m = case.bus.monitor
    case.bus.chip_delay = cycles
    m.ack_tol, m.flag_tol, m.join_tol = m.ack_tol + cycles, m.flag_tol + cycles, m.join_tol + cycles
    case.name += f"_d{cycles}"
    return case


def neighbours(rng):
    """Pairs (chip frame, node frame) that differ in one place of the arbitration field: each
    identifier bit, RTR, standard against extended, both ways round."""
    pairs = []
    base = rng.randrange(0x7F0)
    for bit in range(11):
        pairs.append((Frame(base, b"\x11"), Frame(base ^ 1 << bit, b"\x22")))
    xb = rng.randrange(0x7F0) << 18 | rng.randrange(1 << 18)
    for bit in (0, 1, 8, 16, 17, 18, 19, 28):
        pairs.append((Frame(xb, b"\x33", True), Frame((xb ^ 1 << bit), b"\x44", True)))
    pairs = [(a, b) for a, b in pairs if b.id >> (18 if b.ext else 0) < 0x7F0]
    s = rng.randrange(0x7F0)
    pairs.append((Frame(s, b"\x55"), Frame(s, rtr=True)))             # data before remote
    pairs.append((Frame(s << 18 | 5, b"\x66", True), Frame(s, b"\x77")))   # standard first
    pairs.append((Frame(s << 18 | 9, b"\x88", True), Frame(s << 18 | 9, ext=True, rtr=True)))
    pairs.append((Frame(s << 18 | 7, b"\x99", True), Frame(s, rtr=True)))  # IDE decides
    return pairs + [(b, a) for a, b in pairs]


def arb_key(f):
    """Order of arbitration (section 3.1.1): the bits after the start of frame, 0 wins."""
    return [b for n, bs in f.fields() for b in bs if n in ("arb", "ctl")]


def case_arbitration(P, pairs, name="arb"):
    """Each pair starts at the same moment: both sides wait while a third node's frame is on
    the bus. The loser must send its frame right after the winner's."""
    gap = 700 * P
    tx = []

    def build(bus):
        a, c = bus.node("a", offset=0.0005), bus.node("c", offset=-0.0005)
        for i, (mine, other) in enumerate(pairs):
            t = READY + i * gap
            c.send(Frame(1, bytes(8)), at=t)
            a.send(other, at=t + 30 * P)
            tx.append((mine, t + 30 * P))
    dummy = CanBus(P)
    build(dummy)
    want = tx[:]
    del tx[:]
    return Case(name, P, tx=want, n_rx=2 * len(pairs), build=build, bits=700 * len(pairs))


def check_arbitration(run, pairs, vcd_dir=None):
    n = check_exchange(run, vcd_dir)
    frames = run.mon.frames
    assert len(frames) == 3 * len(pairs)
    lost = 0
    for i, (mine, other) in enumerate(pairs):
        blocker, first, second = frames[3 * i:3 * i + 3]
        win = arb_key(mine) < arb_key(other)
        assert first.frame == (mine if win else other), (i, str(first.frame))
        assert first.by_chip == win and first.chip_lost == (not win)
        assert second.frame == (other if win else mine)
        lost += not win
        # no gap: each frame starts right after the intermission of the one before
        for x, y in ((blocker, first), (first, second)):
            assert abs(y.t - x.t_end - 3 * run.case.P) < 0.35 * run.case.P, (x.t_end, y.t)
    assert run.can["arb_lost"] == lost and 0 < lost < len(pairs)
    a = run.bus.nodes[0]
    assert sum("lost" in e[1] for e in a.log) == len(pairs) - lost
    return n


# ---- errors

def case_no_ack(P, tries=3):
    """The only other node listens but never acknowledges."""
    return Case("noack", P, tx=[Frame(0x2F3, b"\x01\x02\x03"), Frame(0x111, b"x")], tries=tries,
                build=one_node(ack=False), bits=2000)


def check_no_ack(run):
    no_violations(run)
    tries = run.case.settings["tries"]
    assert run.tx_res == [ERR_ACK, ERR_ACK]
    assert chip_errors(run) == {"err_ack": 2 * tries} and len(run.mon.frames) == 2 * tries
    assert run.can["tec"] == 16 * tries == run.mon.chip_tec and run.can["sent"] == 0
    assert all(f.error == "ack" and f.by_chip and not f.acked for f in run.mon.frames)
    assert len(run.mon.flag_starts) == 2 * tries                # an error flag each time


def case_late_ack(P):
    """No limit on tries; the other node starts to acknowledge late. Until then the chip gets
    error passive: 16 tries with an error flag, then without one and with longer pauses."""
    return Case("lateack", P, tx=[Frame(0x2F3, b"\x01\x02\x03"), Frame(0x111, b"x")], tries=0,
                build=one_node(ack_from=READY + 2700 * P), bits=5000)


def check_late_ack(run, vcd_dir=None):
    no_violations(run)
    n = run.can["err_ack"]
    assert run.tx_res == [OK, OK] and n > 20 and chip_errors(run) == {"err_ack": n}
    assert len(run.mon.flag_starts) == 16 and len(run.mon.frames) == n + 2
    assert run.can["tec"] == 126 == run.mon.chip_tec            # 128 stays, then two successes
    a, = run.bus.nodes
    # an error passive sender is not heard: the listener took every try for a good frame
    assert [f for _, f in a.received][-2:] == [f for f, _ in run.case.tx]
    return sigrok(run, vcd_dir) if vcd_dir else None


KINDS = ["crc", "stuff", "crcdel", "ackdel", "eof"]


def case_corrupt(P, kind, ext=False):
    """Node a sends five frames; the second and the fourth are damaged the first time: a bit of
    the CRC sequence inverted, a stuff bit missing, or a dominant bit in a fixed-form field. The
    chip must answer with an error flag, drop the frame and take the repeated one."""
    rng = random.Random(P + len(kind))
    frames = [rand_frame(rng, rtr=0, ext=ext) for _ in range(5)]
    for i in (1, 3):                                            # (these have stuff bits)
        frames[i] = Frame(frames[i].id, bytes([0x00, 0xFF, 0x55 + i]), bool(ext))

    def flips(f):
        w = f.wire()
        n, bits = len(w), [b for b, _ in w]
        if kind == "crc":               # a CRC bit whose inversion moves no stuff bit
            stuffed = [k for k, (_, st) in enumerate(_stuffed(f)) if st]
            for i in range(n - 11, 0, -1):
                new = bits[:n - 10]
                new[i] ^= 1
                if w[i][1] == "crc" and _stuff_places(new) == stuffed:
                    return {i: new[i]}
        if kind == "stuff":             # a stuff bit of the data field like the bits before it
            for i, (b, st) in enumerate(_stuffed(f)):
                if st and w[i][1] == "data":
                    return {i: b ^ 1}
        return {n - 10: 0}              # the CRC delimiter

    def build(bus):
        a = bus.node("a")
        a.send(*frames, at=READY)
        if kind in ("ackdel", "eof"):
            for n in (1, 4):
                a.jam(kind, 3 if kind == "eof" else 0, frame=n)
        else:
            a.corrupt = [None, flips(frames[1]), None, None, flips(frames[3])]
        if kind == "crc":               # (without any ACK node a would stop the frame first)
            bus.node("b", crc_blind=True)
        return frames
    return Case(f"corrupt_{kind}{'_x' if ext else ''}", P, n_rx=5, build=build, bits=800)


def _stuffed(f):
    return stuff([b for _, bs in f.fields() for b in bs])


def _stuff_places(bits):
    """Indices of the bits a receiver drops as stuff bits (None: a stuff error)."""
    out, run, prev = [], 0, None
    for i, b in enumerate(bits):
        if run == 5:
            if b == prev:
                return None
            out.append(i)
            prev, run = b, 1
            continue
        run = run + 1 if b == prev else 1
        prev = b
    return None if run == 5 else out    # (five equal bits at the end need a stuff bit too)


def check_corrupt(run, kind, vcd_dir=None):
    no_violations(run)
    assert run.rx == run.case.nodes, "exactly the good copies, in order"
    err = {"crc": "err_crc", "stuff": "err_stuff"}.get(kind, "err_form")
    assert chip_errors(run) == {err: 2}, chip_errors(run)
    assert run.can["received"] == 5 and run.can["rec"] == 0 == run.mon.chip_rec
    broken = [f for f in run.mon.frames if not f.ok]
    assert [f.error for f in broken] == [kind if kind in ("crc", "stuff") else "form"] * 2
    assert len(run.mon.frames) == 7 and len(run.mon.flag_starts) == 2
    assert all(f.chip_acked == (kind in ("ackdel", "eof")) for f in broken)
    return sigrok(run, vcd_dir) if vcd_dir else None


PLACES = ["ctl", "data", "crc", "crcdel", "ackdel", "eof", "eof6"]


def case_bit_error(P, ext=False):
    """The other node drives a dominant bit over a recessive one of the chip's frame, each
    time in another field, so that the frame needs eight tries. (In the last bit of the end of
    frame only the sender sees an error: the receiver gets that frame twice, as in any CAN.)"""
    f = Frame(0x0ABCDE5 if ext else 0x155, bytes([0xF7, 0x55, 0x12]), ext)
    w = f.wire()

    def build(bus):
        a = bus.node("a")
        for k, place in enumerate(PLACES):
            fld = place[:3] if place == "eof6" else place
            bits = [b for b, n in w if n == fld]
            i = 6 if place == "eof6" else max(j for j, b in enumerate(bits) if b)
            a.jam(fld, i if fld in ("ctl", "data", "crc") or place == "eof6" else 0, frame=k)
        return a
    return Case("biterr" + ("_x" if ext else ""), P, tx=[f, Frame(0x700, b"\xAA")], tries=9,
                build=build, bits=1500)


def check_bit_error(run, vcd_dir=None):
    no_violations(run)
    n = len(PLACES)
    assert run.tx_res == [OK, OK] and chip_errors(run) == {"err_bit": n}, chip_errors(run)
    assert run.can["tec"] == 8 * n - 2 == run.mon.chip_tec
    assert [f.error for f in run.mon.frames] == ["bit"] * 4 + ["form"] * 3 + [None, None]
    assert len(run.mon.flag_starts) == n
    f, g = [f for f, _ in run.case.tx]
    assert [x for _, x in run.bus.nodes[0].received] == [f, f, g]
    return sigrok(run, vcd_dir) if vcd_dir else None


def case_bus_off(P):
    """32 bit errors in a row: the chip goes error passive, then bus off, and keeps off the
    bus (no ACK) until 128 times 11 recessive bits have passed. After that it works again."""
    f = Frame(0x155, b"\xF7\x55\x12")

    def build(bus):
        a, b = bus.node("a"), bus.node("b")
        for k in range(32):
            a.jam("data", 1, frame=k)
        b.send(Frame(0x222, b"off"), at=READY + 1700 * P)       # the chip is off by then
        b.send(Frame(0x333, b"on"), at=READY + 3500 * P)
        return a, b
    return Case("busoff", P, tx=[f, (Frame(0x100, b"back"), READY + 3300 * P)],
                n_rx=1, tries=0, recover=1, build=build, bits=4000)


def check_bus_off(run, vcd_dir=None):
    no_violations(run)
    assert run.tx_res == [BUS_OFF, OK] and chip_errors(run) == {"err_bit": 32}
    assert [str(f) for f in run.rx] == [str(Frame(0x333, b"on"))]
    ok = [f for f in run.mon.frames if f.ok]
    assert [f.frame.id for f in ok] == [0x222, 0x100, 0x333]
    assert not ok[0].chip_acked and ok[2].chip_acked and len(run.mon.flag_starts) == 16
    assert run.can["tec"] == 0 == run.can["passive"]
    return sigrok(run, vcd_dir) if vcd_dir else None


def case_overload(P):
    """Another node sends an overload flag after the chip's frame, after a frame the chip
    received, and in the last bit of an end of frame: the frames stay valid, and the chip
    waits until the overload is over."""
    def build(bus):
        a, b = bus.node("a"), bus.node("b")
        a.send(Frame(0x10, b"one"), Frame(0x11, b"two"), Frame(0x12, b"three"), at=READY)
        a.jam("int", 0, frame=0)
        a.jam("int", 1, frame=1)
        b.jam("eof", 6, frame=2)                                # b receives this one
        b.jam("int", 0, frame=3)
        b.jam("int", 0, frame=4)                                # after the chip's first frame
        return a, b
    return Case("overload", P, tx=[Frame(0x400, b"chip"), Frame(0x401, b"chip2")], n_rx=3,
                build=build, bits=800)


def check_overload(run, vcd_dir=None):
    no_violations(run)
    assert run.tx_res == [OK, OK] and chip_errors(run) == {}
    a, b = run.bus.nodes
    assert sum("overload" in e[1] for e in b.log) >= 3
    # a sent frame 2 and saw its last bit overwritten: it repeats it (chip and b get it twice)
    assert [f.data for f in run.rx] == [b"one", b"two", b"three", b"three"]
    assert [f.data for _, f in b.received] == [b"one", b"two", b"three", b"three", b"chip",
                                               b"chip2"]
    return sigrok(run, vcd_dir) if vcd_dir else None


def case_glitch(P):
    """Short dominant pulses on the idle bus are not a start of frame."""
    def build(bus):
        a = bus.node("a")
        a.send(Frame(0x3A5, b"after"), at=READY + 60 * P)
        bus.glitches = [(READY + 20 * P, P // 3), (READY + 40 * P + 7, P // 2)]
        return a
    return Case("glitch", P, n_rx=1, build=build, bits=100)


def case_overrun(P, hold=170):
    """Nobody empties the receive queue (7 frames) while 10 arrive: the last three are lost
    and counted, but still acknowledged."""
    frames = [Frame(0x200 + i, bytes([i])) for i in range(10)]
    return Case("overrun", P, n_rx=7, rx_hold=READY + 80 * 10 * P,
                build=lambda bus: bus.node("a").send(*frames, at=READY), bits=100)


def check_overrun(run):
    no_violations(run)
    assert [f.id for f in run.rx] == [0x200 + i for i in range(7)]
    assert run.can["received"] == 10 and run.can["overruns"] == 3 and chip_errors(run) == {}
    assert len(run.bus.nodes[0].sent) == 10


def long_frames():
    """Frames with few edges (long runs) and with many, all of the maximum length."""
    return [Frame(0x1FBFFFFF, b"\xff" * 8, True), Frame(0, bytes(8), True),
            Frame(0x0AAAAAAA, b"\x55" * 8, True), Frame(0x07C1F07C, b"\xf8\x3e\x0f\x83\xe0" * 1
                                                       + b"\xf8\x3e\x0f", True)]


def case_offset(P, ppm, name="offset"):
    """Both ways with the other node's bit time off by ppm; the chip's clock is exact."""
    off = ppm / 1e6

    def build(bus):
        a = bus.node("a", offset=off)
        a.send(*long_frames(), at=READY)
        return a
    return Case(f"{name}{ppm:+d}", P, tx=[(f, READY + 700 * P) for f in long_frames()], n_rx=4,
                build=build, bits=800)


def case_close_starts(P, ds, delta=None, name="close"):
    """On a free bus node a starts ds[i] cycles after the moment the chip would start by itself
    (negative: before). delta: what the program needs from tx_at to its start bit."""
    f = Frame(0x2A5, b"\x00\x5A\xFF")
    gap = 420 * P

    def build(bus):
        a = bus.node("a")
        if delta is not None:
            for i, d in enumerate(ds):
                # alternately a higher and a lower identifier than the chip's
                a.send_exact(Frame(0x2A1 + 8 * (i & 1), b"a"), READY + i * gap + delta + d)
    return Case(name, P, tx=[(f, READY + i * gap) for i in range(len(ds))],
                n_rx=0 if delta is None else len(ds), build=build, bits=420 * len(ds))


def check_close_starts(run, ds, delta):
    """The chip keeps the other node's bit grid, wherever that node's start bit falls."""
    P, m = run.case.P, run.mon
    assert not m.violations, m.violations[:6]
    clean(run)
    assert len(m.frames) == 2 * len(ds) and all(f.ok for f in m.frames)
    first = [m.frames[2 * i].t - READY - 420 * P * i - delta for i in range(len(ds))]
    assert sum(abs(x - d) < 1 for x, d in zip(first, ds) if d < -8) == sum(d < -8 for d in ds)
    # frames won by the chip after node a's start bit: it did join within the bit
    assert any(m.frames[2 * i].by_chip and d < -8 for i, d in enumerate(ds))
