"""Tests of the CAN bus model itself (test/models/can_bus.py): no chip, no driver.

1. Reference nodes among themselves, decoded by sigrok, and the CRC against its published
   check value: the model speaks CAN.
2. Negative controls: a scripted TXD waveform plays a chip that does everything right (no
   violation), then the same with one fault each; the monitor must report exactly that fault."""
import os
import random
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "test"))

import can_cases as cc  # noqa: E402
from models.can_bus import CanBus, Frame, crc15  # noqa: E402

VCD_DIR = os.path.join(HERE, "..", "..", "test", "sim_build", "can_iss_vcd")
P = 120
T0 = 40 * P                             # start of the frame under test: long after bus idle


def play(wave, build=None, until=T0 + 260 * P, **kw):
    """Run a bus with TXD following wave = [(time, level)]."""
    bus = CanBus(P, chip_from=0, **kw)
    if build:
        build(bus)
    level, wave = 1, sorted(wave)
    for t in range(until):
        while wave and wave[0][0] <= t:
            level = wave.pop(0)[1]
        bus.advance(t, level)
    return bus


def bits_at(t, bits):
    """TXD changes for a bit list starting at time t, then recessive."""
    return [(t + i * P, b) for i, b in enumerate(bits)] + [(t + len(bits) * P, 1)]


def texts(bus):
    return [v[1] for v in bus.monitor.violations]


# --------------------------------------------------------------------------- the model speaks CAN

def test_crc15_check_value():
    assert crc15([b >> i & 1 for b in b"123456789" for i in range(7, -1, -1)]) == 0x059E


@pytest.mark.parametrize("seed", range(4))
def test_nodes_against_sigrok(seed):
    """Three nodes with clocks up to 0.5 % apart; every frame seen by all and by sigrok."""
    rng = random.Random(seed)
    frames = (cc.all_types() + [cc.rand_frame(rng) for _ in range(12)])[seed % 2::2]
    bus = CanBus(P)
    nodes = [bus.node(n, offset=o) for n, o in (("a", 0.0), ("b", 0.005), ("c", -0.005))]
    for i, f in enumerate(frames):
        nodes[i % 3].send(f, at=T0)
    end = T0 + 170 * P * len(frames)
    for t in range(end):
        bus.advance(t, 1)
    seen = [f.frame for f in bus.monitor.frames if f.ok]
    assert sorted(map(str, seen)) == sorted(map(str, frames)) and len(bus.monitor.frames) == \
        len(frames)
    for n in nodes:
        assert not [e for e in n.log if "error" in e[1]] and not n.queue
        assert len(n.sent) + len(n.received) == len(frames)
    assert not bus.monitor.violations

    class R:                                                # what cc.sigrok needs of a run
        case = type("C", (), {"P": P, "name": f"model{seed}"})
        mon, cycles = bus.monitor, end
    R.bus = bus
    assert cc.sigrok(R, VCD_DIR) == len(frames)


# --------------------------------------------------------------------------- the chip as sender

F = Frame(0x2A5, b"\x00\x5A\xFF")                            # has stuff bits
WIRE = [b for b, _ in F.wire()]
NAMES = [n for _, n in F.wire()]
N = len(WIRE)


def ack_node(bus):
    bus.node("a")


def test_good_sender():
    bus = play(bits_at(T0, WIRE), ack_node)
    assert texts(bus) == []
    assert [(f.frame, f.by_chip, f.ok, f.t) for f in bus.monitor.frames] == [(F, True, True, T0)]


def _changed(**at):
    w = list(WIRE)
    for i, b in at.items():
        w[int(i[1:])] = b
    return w


def _first_stuff():
    return next(i for i, (_, st) in enumerate(cc._stuffed(F)) if st and NAMES[i] == "data")


def sender_faults():
    s = _first_stuff()
    crc_last = max(i for i, n in enumerate(NAMES) if n == "crc")
    bad_crc = next(w for i in range(crc_last, 0, -1)
                   for w in [_changed(**{f"i{i}": WIRE[i] ^ 1})] if NAMES[i] == "crc"
                   and cc._stuff_places(w[:N - 10])
                   == cc._stuff_places(WIRE[:N - 10]))
    good = bits_at(T0, WIRE)
    shifted = [(t + 3 if t == T0 + s * P else t, b) for t, b in good]
    slow = [(round(T0 + i * P * 1.02), b) for i, b in enumerate(WIRE)] + [(T0 + 2 * N * P, 1)]
    rec = next(i for i in range(N) if NAMES[i] == "data" and WIRE[i] and WIRE[i + 1])
    glitch = good + [(T0 + rec * P + 5, 0), (T0 + rec * P + 15, 1)]
    return {
        "stuff bit missing": (bits_at(T0, WIRE[:s] + [WIRE[s - 1]] + WIRE[s + 1:]),
                              "sent a frame with a stuff error"),
        "wrong CRC": (bits_at(T0, bad_crc), "sent a frame with a wrong CRC"),
        "CRC delimiter dominant": (bits_at(T0, _changed(**{f"i{N - 10}": 0})),
                                   "sent a frame with a form error"),
        "end of frame dominant": (bits_at(T0, _changed(**{f"i{N - 5}": 0})),
                                  "sent a frame with a form error"),
        "drives its own ACK slot": (bits_at(T0, _changed(**{f"i{N - 9}": 0})),
                                    "drives the ACK slot of its own frame"),
        "one edge 3 cycles late": (shifted, "3 cycles off its bit grid"),
        "bit time 2 % long": (slow, "off its bit grid"),
        "short pulse": (glitch, "shorter than a bit"),
        "too early after a frame": (good + bits_at(T0 + (N + 1) * P, WIRE),
                                    "dominant in the intermission"),
        "one bit too early": (good + bits_at(T0 + (N + 2) * P, WIRE), "before the bus is free"),
    }


@pytest.mark.parametrize("name", sender_faults())
def test_sender_fault_reported(name):
    wave, want = sender_faults()[name]
    assert any(want in v for v in texts(play(wave, ack_node))), \
        (name, texts(play(wave, ack_node))[:4])


def test_two_frames_back_to_back_ok():
    """The earliest legal second frame: three bits of intermission after the first."""
    bus = play(bits_at(T0, WIRE) + bits_at(T0 + (N + 3) * P, WIRE), ack_node)
    assert texts(bus) == [] and sum(f.ok for f in bus.monitor.frames) == 2


def arb_bus(bus):
    a = bus.node("a")
    a.send(Frame(0x2A1, b"win"), at=T0 - P)                  # lower identifier: node a wins
    bus.node("b")


def _arb_start():
    return round(play([], arb_bus).monitor.frames[0].t)


def test_lost_arbitration():
    """0x2A5 against 0x2A1: the chip must stop at the first bit it sends recessive and sees
    dominant; going on is reported."""
    t = _arb_start()
    i = next(k for k, (x, y) in enumerate(zip(WIRE, Frame(0x2A1, b"win").wire())) if x != y[0])
    ack = t + (len(Frame(0x2A1, b"win").wire()) - 9) * P
    ok = bits_at(t, WIRE[:i + 1]) + bits_at(ack, [0])
    bus = play(ok, arb_bus)
    assert texts(bus) == [] and bus.monitor.frames[0].chip_lost
    bus = play(bits_at(t, WIRE), arb_bus)
    assert "drives the bus after losing the arbitration" in texts(bus)


def test_bit_error_needs_flag():
    """Node a overwrites a recessive bit of the chip's data: the chip must send its flag."""
    def build(bus):
        bus.node("a").jam("data", k)
    i0 = NAMES.index("data")
    k = next(j for j in range(1, 30) if WIRE[i0 + j])
    good = bits_at(T0, WIRE[:i0 + k + 1] + [0] * 6)
    bus = play(good, build)
    assert texts(bus) == [] and bus.monitor.frames[0].error == "bit"
    for flag in (0, 5, 7):
        t = texts(play(bits_at(T0, WIRE[:i0 + k + 1] + [0] * flag), build))
        assert t, f"flag of {flag} bits not reported"


# ------------------------------------------------------------------------- the chip as receiver

def one_frame(corrupt=None, **kw):
    def build(bus):
        a = bus.node("a", **kw)
        if corrupt:
            a.corrupt = [corrupt]
        a.send(F, at=T0 - P)
    return build


def _start(build):
    return round(play([], build).monitor.frames[0].t)


def test_good_receiver():
    b = one_frame()
    t = _start(b)
    bus = play(bits_at(t + (N - 9) * P, [0]), b)
    assert texts(bus) == [] and bus.monitor.frames[0].ok and bus.monitor.frames[0].chip_acked


@pytest.mark.parametrize("off,length,want", [
    (0, 0, "no ACK for a good frame"), (0.2, 1, "off the bit boundary"),
    (-0.2, 1, "off the bit boundary"), (0, 0.8, "shorter than a bit"),
    (-3, 1, "drives a bit of another node's frame"), (3, 1, "without a reason")])
def test_ack_fault_reported(off, length, want):
    b = one_frame()
    t = _start(b) + round((N - 9 + off) * P)
    wave = [(t, 0), (t + round(length * P), 1)] if length else []
    assert any(want in v for v in texts(play(wave, b))), texts(play(wave, b))[:4]


def test_ack_of_wrong_crc_reported():
    crc = next(w for w, m in [sender_faults()["wrong CRC"]])
    bad = [b for _, b in crc][:N]
    diff = {i: b for i, (b, g) in enumerate(zip(bad, WIRE)) if b != g}
    b = one_frame(diff)
    t = _start(b)
    assert any("ACK for a frame with a wrong CRC" in v
               for v in texts(play(bits_at(t + (N - 9) * P, [0]), b)))


def test_receiver_error_flag():
    """Stuff error by node a: six dominant bits from the next bit on, not fewer, more or late."""
    s = _first_stuff()
    b = one_frame({s: WIRE[s] ^ 1})
    t = _start(b) + (s + 1) * P
    assert texts(play(bits_at(t, [0] * 6), b, until=t + 40 * P)) == []
    for wave, want in (([], "error flag missing"), (bits_at(t, [0] * 4), "too short"),
                       (bits_at(t, [0] * 8), "without a reason"),
                       (bits_at(t + P // 4, [0] * 6), "error flag starts")):
        v = texts(play(wave, b, until=t + 40 * P))
        assert any(want in x for x in v), (want, v[:4])


def test_flag_without_error_reported():
    b = one_frame()
    t = _start(b) + 20 * P
    assert any("drives a bit of another node's frame" in v
               for v in texts(play(bits_at(t, [0] * 6), b)))
