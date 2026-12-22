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
from models.can_bus import CanBus, Frame, crc15  # noqa: E402
from sigrok_decode import PinRecorder, decode  # noqa: E402

TXD, RXD = 7, 6                        # uio pins
REAL_NS = 16.666667
F_CLK = 60_000_000
RATE = {480: "125k", 240: "250k", 120: "500k", 60: "1M"}
OK, ERR_BIT, ERR_ACK, ERR_STUFF, ERR_CRC, ERR_FORM, ERR_LATE, BUS_OFF = range(8)
READY = 4000                           # cycles after the start by which the chip listens

# struct can_t (sw/include/can.h), as words
CAN_T = ("tab " * 16 + "r t period rxd s sjw neg_sjw edge to_next idle free_at sending mine head tail received overruns sent arb_lost "
         "err0 err_bit err_ack err_stuff err_crc err_form err_late err7 tec rec passive").split()


class Case:
    """Parameters of one run. tx: frames the chip sends, [Frame or (Frame, not before cycle)].
    build(bus): adds the other nodes. The run ends when the program is done and the bus has
    been quiet for a while."""

    def __init__(self, name, P, tx=(), n_rx=0, build=None, bus=None, bits=0, **settings):
        self.name, self.P = name, P
        self.tx = [t if isinstance(t, tuple) else (t, 0) for t in tx]
        self.n_rx = n_rx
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
    runs with such frames the copy holds each complete frame with its original edges, but moved
    apart (after 700 recessive bits) and without the broken-off frames in between."""
    P, edges, frames = run.case.P, run.bus.edges, [f for f in run.mon.frames if f.ok]
    rec = PinRecorder(["can"], clock_period_ns=REAL_NS)
    plain = len(frames) == len(run.mon.frames) and \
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
            for t, lv in edges:
                if f.t < t < f.t_end:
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
