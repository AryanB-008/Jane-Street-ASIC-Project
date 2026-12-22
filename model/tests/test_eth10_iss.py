"""10BASE-T transmitter in C (sw/lib/eth10.c, sw/examples/eth_udp.c, sw/tests/eth10_api.c) on the
ISS, judged by the receiver model test/models/eth10_rx.py (written from IEEE 802.3, see there
for its checks) and, for whole packets, by tcpdump if it is installed. The RTL version is
test/test_eth10.py. The model itself is tested here too (bad signals must be reported)."""
import os
import random
import shutil
import subprocess
import sys
import zlib

import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "..", "test"))

from test_protocols_iss import Prog  # noqa: E402
from metronome.iss import HALT_EBREAK, HALTED, RUNNING  # noqa: E402
from models.eth10_rx import (Eth10Receiver, inet_sum, line_signal, parse_udp,  # noqa: E402
                             write_pcap)

NS = 1000 / 60
TD = (0, 1)                      # GPIO bits of TD+ and TD- in eth_udp.c
FAST = dict(frames=1, burst=1, interval=1000, settle=0, count_digits=0)


def s32(v):
    return v - (1 << 32) if v & 0x8000_0000 else v


def run(prog="eth_udp", pins=TD, link_ms=(8.0, 24.0), max_cycles=3_000_000, stall=None,
        head=b"", data=b"", addr=b"", **settings):
    """Run the program; returns (Prog, Result of the receiver model, edges [(cycle, p, n)]).
    head / data: bytes for the frame buffer from offset 0 / 42; addr: the `addr` struct.
    stall = (cycle, length): the host halts thread 0 for that long (what a debugger could do),
    to provoke late words."""
    p = Prog(prog)
    for k, v in ({**FAST, **settings} if prog == "eth_udp" else settings).items():
        p.set_word(k, v)
    if head:
        p.set_bytes("frame", head)
    if data:
        p.set_bytes("frame", p.bytes("frame", 42) + data)
    if addr:
        p.set_bytes("addr", addr)
    m = p.m
    m.enable(1)
    rx, edges, last = Eth10Receiver(NS, link_ms=link_ms), [], (0, 0)
    rx.edge(0, 0, 0)
    step, (bp, bn) = m.step, pins
    while m.cycle < max_cycles:
        step()
        v = ((m.pad_val >> bp) & 1, (m.pad_val >> bn) & 1)
        if v != last:
            edges.append((m.cycle - 1, *v))
            rx.edge(m.cycle - 1, *v)
            last = v
        if m.status[0] != RUNNING and stall is None:
            break
        if stall is not None:
            if m.cycle == stall[0]:
                m.status[0] = HALTED
            if m.cycle == stall[0] + stall[1]:
                m.status[0], stall = RUNNING, None
    assert m.status[0] == HALT_EBREAK and p.word("done") == 0x600D
    return p, rx.decode(m.cycle), edges


def padded(b):
    return b + bytes(max(0, 60 - len(b)))


def with_fcs(b):
    return b + zlib.crc32(b).to_bytes(4, "little")


def check_exact(r):
    """What a crystal-exact transmitter without jitter must give, beyond the standard."""
    for f in r.frames:
        assert f.max_dev_ns < 1e-3 and abs(f.bit_ns - 100) < 1e-3
        assert abs(f.idl_ns - 300) < 1e-3
        if f.idle_gap_ns is not None:
            assert f.idle_gap_ns >= 9600 - 1e-3      # 9.6 us even from the end of the mark


# ------------------------------------------------------------------------------ frames

@pytest.mark.parametrize("sizes", [(14, 59, 60), (61, 62, 63), (64, 65, 100), (255, 256, 511),
                                   (1513,), (1514,)])
def test_raw_frames_iss(sizes):
    """Random frames, every size class (padding, odd, even, largest), sent twice back to back."""
    rng = random.Random(sizes[0])
    for n in sizes:
        body = rng.randbytes(n)
        p, r, edges = run(raw_len=n, burst=2, head=body)
        assert r.errors == []
        assert [f.data for f in r.frames] == [with_fcs(padded(body))] * 2
        check_exact(r)
        assert abs(r.frames[1].gap_ns - 9900) < 1e-3     # the driver's own minimum, reached
        assert (p.word("sent"), p.word("errors")) == (2, 0)
        assert edges[0][0] == p.word("t_start") - round(r.frames[1].t_start / NS
                                                        - r.frames[0].t_start / NS)


@pytest.mark.parametrize("byte", [0x00, 0xFF, 0x55, 0xAA])
def test_constant_payload_iss(byte):
    body = bytes([byte]) * 100
    p, r, _ = run(raw_len=100, head=body)
    assert r.errors == [] and r.frames[0].data == with_fcs(body)


def tcpdump_lines(path):
    out = subprocess.run(["tcpdump", "-r", path, "-nn", "-e", "-vv", "-t"], capture_output=True,
                         text=True)
    assert out.returncode == 0, out.stderr
    return out.stdout


@pytest.mark.parametrize("n", [0, 1, 17, 18, 19, 333, 1471, 1472])
def test_udp_iss(n, tmp_path):
    """Random addresses, ports and payload; both checksums; two packets in a row."""
    rng = random.Random(n + 7)
    addr, pay = rng.randbytes(20), rng.randbytes(n)
    sport, dport = rng.randrange(1, 1 << 16), rng.randrange(1, 1 << 16)
    ports = sport.to_bytes(2, "little") + dport.to_bytes(2, "little")
    p, r, _ = run(data_len=n, frames=2, data=pay, addr=addr + ports)
    assert r.errors == [] and len(r.frames) == 2 and p.word("errors") == 0
    check_exact(r)
    for i, f in enumerate(r.frames):
        u = parse_udp(f.data)
        assert (u["dst"], u["src"], u["src_ip"], u["dst_ip"]) == (addr[:6], addr[6:12],
                                                                  addr[12:16], addr[16:])
        assert (u["src_port"], u["dst_port"], u["payload"]) == (sport, dport, pay)
        assert u["udp_checksum"] and u["ident"] == i and u["ttl"] == 64
    if shutil.which("tcpdump"):
        text = tcpdump_lines(write_pcap(str(tmp_path / "a.pcap"), [f.data for f in r.frames]))
        assert "bad" not in text and "wrong" not in text and "invalid" not in text, text
        assert text.count("UDP, length %d" % n) == 2, text


def test_default_message_iss(tmp_path):
    """The example as it is: text with a counter, broadcast; tcpdump reads the same."""
    p, r, _ = run(frames=12, count_digits=4)
    assert r.errors == [] and p.word("sent") == 12
    pay = [parse_udp(f.data)["payload"] for f in r.frames]
    assert pay == [b"Hello from Metronome, packet %04d" % i for i in range(12)]
    if shutil.which("tcpdump"):
        text = tcpdump_lines(write_pcap(str(tmp_path / "a.pcap"), [f.data for f in r.frames]))
        assert text.count("192.168.1.77.5005 > 192.168.1.255.5005: [udp sum ok] UDP, length 33") \
            == 12, text


def test_tcpdump_sees_a_bad_checksum(tmp_path):
    if not shutil.which("tcpdump"):
        pytest.skip("tcpdump is not installed")
    _, r, _ = run()
    d = bytearray(r.frames[0].data)
    d[50] ^= 1
    assert "bad udp cksum" in tcpdump_lines(write_pcap(str(tmp_path / "a.pcap"), [bytes(d)]))


# --------------------------------------------------------------------------- link pulses

def test_link_pulses_real_time_iss():
    """At the standard's times: a pulse at start, one 16 ms later, a frame, one 16 ms after it."""
    p, r, _ = run(frames=1, settle=1_000_000, interval=1_000_000)
    assert r.errors == []
    assert len(r.frames) == 1 and len(r.pulses) == 3
    assert all(abs(w - 100) < 1e-3 for _, w, _ in r.pulses)
    assert abs(r.pulses[1][0] - r.pulses[0][0] - 16e6) < 1e-3
    assert abs(r.pulses[2][0] - r.frames[0].t_end - 16e6) < 1e-3


def test_link_pulses_scaled_iss():
    """The same with 0.1 ms spacing: many pulses between many frames. (Upper limit 0.2 ms, not
    0.15: the time to build a packet, here 0.06 ms, does not scale.)"""
    p, r, _ = run(frames=5, settle=60000, interval=40000, link_cycles=6000, link_ms=(.05, .2))
    assert r.errors == [] and len(r.frames) == 5
    assert len(r.pulses) == 60000 // 6000 + 5 * (40000 // 6000)
    assert p.word("errors") == 0


def test_api_iss():
    """eth10_send() length check, eth10_poll() from a main loop, TD- on a uio pin."""
    p, r, _ = run("eth10_api", pins=(4, 8), link_ms=(0.1, 0.45))
    assert (s32(p.word("res_short")), s32(p.word("res_long")), p.word("res_ok")) == (
        0xFFFF_FFFE - (1 << 32), 0xFFFF_FFFE - (1 << 32), 0)
    assert p.m.pad_oe >> 1 & 1 == 1                    # TD- driven, never floating
    assert [f.data for f in r.frames] == [with_fcs(bytes(i * 3 & 0xFF for i in range(80)))]
    # the program then stays away for 60000 cycles = 1 ms: both sides must see it
    assert r.texts == ["line silent for %.3f ms" % ((r.pulses[-1][2]) / 1e6)]
    assert s32(p.word("poll_after_stall")) == -1
    assert p.word("polls_late") == 0 and p.word("polls_sent") == len(r.pulses) - 1 >= 5


# ------------------------------------------------------------- other threads, late words

def test_busy_threads_do_not_move_the_wire_iss():
    """A UART on port 2 and a compute loop on two other threads: every edge of TD+ and TD-
    stays on the same cycle, counted from the first one."""
    body = random.Random(5).randbytes(301)
    runs = [run(raw_len=301, burst=2, frames=2, settle=20000, link_cycles=6000,
                link_ms=(.05, .2), head=body, busy=b) for b in (0, 1)]
    for p, r, e in runs:
        assert r.errors == [] and len(r.frames) == 4 and p.word("errors") == 0
    rel = [[(c - e[0][0], a, b) for c, a, b in e] for _, _, e in runs]
    assert rel[0] == rel[1] and len(rel[0]) > 4000
    assert runs[1][0].word("work") not in (0, 1) and runs[0][0].word("work") == 0


def test_too_slow_is_reported_iss():
    """PERIOD 2: a word lasts 64 cycles, the send loop needs 76. Every frame must be reported."""
    p, r, _ = run(period=2, frames=2, burst=2, data=bytes(100), data_len=100)
    assert r.errors
    assert (p.word("sent"), p.word("errors"), s32(p.word("result"))) == (4, 4, -1)


def stall_case(cycle, length, body):
    p, r, _ = run(raw_len=len(body), head=body, stall=(cycle, length))
    # the receiver's verdict on what came out of the pins
    good = r.errors == [] and [f.data for f in r.frames] == [with_fcs(padded(body))]
    return good, p.word("errors")


@pytest.mark.parametrize("shard", range(4))
def test_every_gap_is_reported_iss(shard):
    """The host halts the sending thread at random times for random lengths (the only way to
    delay it: the other threads cannot). If the wire is damaged, the driver says so. (The one
    harmless report: TD-'s last word of an even frame is all idle, so it may come late unseen.)"""
    rng = random.Random(100 + shard)
    body = rng.randbytes(64 + shard)
    _, _, e = run(raw_len=len(body), head=body)
    t0, t1 = e[0][0], e[-1][0]
    seen = {(True, 0): 0, (False, 1): 0, (True, 1): 0}
    for _ in range(45):
        c = rng.randrange(t0 - 160, t1)
        # around the slack of the FIFOs (about 4 words = 384 cycles), where gaps are smallest
        n = rng.choice([rng.randrange(4, 500), rng.randrange(330, 420)])
        good, err = stall_case(c, n, body)
        assert good or err == 1, (c - t0, n, "damaged frame not reported")
        seen[good, err] += 1
    assert seen[True, 0] > 3 and seen[False, 1] > 3 > seen[True, 1], seen


# ----------------------------------------------------------- the receiver model's own tests

def receive(sig, link_ms=(8.0, 24.0), tail=1000.0):
    rx = Eth10Receiver(1.0, link_ms=link_ms)
    rx.edge(-1000.0, 0, 0)
    for t, p, n in sig:
        rx.edge(t, p, n)
    return rx.decode(sig[-1][0] + tail)


GOOD = with_fcs(bytes(range(60)))


def shifted(sig, dt):
    return [(t + dt, p, n) for t, p, n in sig]


def test_model_accepts_a_good_signal():
    r = receive(line_signal(GOOD))
    assert r.errors == [] and r.frames[0].data == GOOD and r.frames[0].fcs_ok
    two = line_signal(GOOD)
    two += shifted(two, 72 * 800 + 9600.0)
    r = receive(two)
    assert r.errors == [] and abs(r.frames[1].gap_ns - 9600) < 1e-6


def test_model_reports_a_wrong_fcs():
    for bit in (0, 100, 60 * 8 + 31):
        d = bytearray(GOOD)
        d[bit // 8] ^= 1 << bit % 8
        r = receive(line_signal(bytes(d)))
        assert r.texts == ["wrong FCS"] and not r.frames[0].fcs_ok


def test_model_reports_a_missing_mid_bit_edge():
    sig = line_signal(GOOD)
    # bit 200's middle: hold the first half's level through the second half
    mid = 200 * 100 + 50.0
    i = next(k for k, s in enumerate(sig) if s[0] == mid)
    lv = sig[i - 1][1:]
    bad = [s for s in sig if s[0] != mid]
    if bad[i][0] == mid + 50 and bad[i][1:] == lv:
        del bad[i]
    r = receive(bad)
    assert any("no mid-bit edge at bit 200" in t for t in r.texts), r.texts


def test_model_reports_a_short_gap():
    a = line_signal(GOOD)
    r = receive(a + shifted(a, 72 * 800 + 9500.0))
    assert r.texts == ["gap between frames 9500.0 ns"] and len(r.frames) == 2


def test_model_reports_timing_errors():
    good = line_signal(GOOD)
    # one edge 16.7 ns (one chip cycle) late
    k = len(good) // 2
    bad = good[:k] + [(good[k][0] + NS, *good[k][1:])] + good[k + 1:]
    assert any("off" in t for t in receive(bad).texts)
    # a gap of one cycle in the middle of the frame
    bad = good[:k] + shifted(good[k:], NS)
    assert any("off" in t for t in receive(bad).texts)
    # the whole frame 0.05 % slow
    bad = [(t * 1.0005, p, n) for t, p, n in good]
    assert any("bit time 100.05" in t for t in receive(bad).texts)
    # TD- one cycle late: the pair is not complementary
    ev = sorted([(t, 0, p) for t, p, _ in good] + [(t + NS, 1, n) for t, _, n in good])
    lv, bad = [0, 0], []
    for t, which, v in ev:
        lv[which] = v
        bad.append((t, *lv))
    assert receive(bad).errors


@pytest.mark.parametrize("idl,ok", [(300, 1), (250, 1), (150, 0), (0, 0), (600, 0)])
def test_model_checks_the_end_of_frame_mark(idl, ok):
    sig = line_signal(GOOD, idl_ns=idl)
    texts = receive(sig).texts
    assert (texts == []) == bool(ok), texts


def test_model_checks_preamble_and_length():
    assert any("preamble" in t for t in receive(line_signal(GOOD, b"\x55" * 6 + b"\xd5")).texts)
    assert any("63 bytes" in t for t in receive(line_signal(with_fcs(bytes(59)))).texts)
    assert any("1519 bytes" in t for t in receive(line_signal(with_fcs(bytes(1515)))).texts)


def test_model_checks_link_pulses():
    def pulses(times, w=100.0):
        return [e for t in times for e in ((t * 1e6, 1, 0), (t * 1e6 + w, 0, 0))]
    assert receive(pulses([0, 16, 32, 40.01, 64])).errors == []
    assert receive(pulses([0, 16], 100 + NS)).texts == ["link pulse 116.7 ns wide"] * 2
    assert receive(pulses([0, 16, 23])).texts == ["link pulse 7.000 ms after the last activity"]
    assert receive(pulses([0, 16, 41])).texts == ["line silent for 25.000 ms"]
    assert receive(pulses([0, 16]), tail=25e6).texts == ["line silent for 25.000 ms at the end"]


def test_model_checks_ip_and_udp():
    _, r, _ = run()
    good = r.frames[0].data
    parse_udp(good)
    for pos, text in ((22, "IP header checksum"), (24, "IP header checksum"),
                      (45, "UDP checksum"), (36, "UDP checksum"), (12, "EtherType")):
        d = bytearray(good)
        d[pos] ^= 0x10
        with pytest.raises(ValueError, match=text):
            parse_udp(bytes(d))
    assert inet_sum(good[14:34]) == 0xFFFF


# ------------------------------------------------------------------------------ receiver
# eth10_recv() in sw/examples/eth_rx.c. The signal is the standard's (line_signal() above, which
# the receiver model accepts), sent by a station with its own clock, phase and edge jitter.
# Larger numbers of trials: model/eth10_rx_trials.py.

sys.path.insert(0, os.path.join(HERE, ".."))
from eth10_rx_trials import result, run_line, single_port, station, trial  # noqa: E402


@pytest.mark.parametrize("wire,ppm,n", [(72, 200, 40), (72, -200, 40), (73, 100, 20),
                                        (300, -200, 15), (1526, 200, 5), (1526, -200, 5)])
def test_receive_random_stations_iss(wire, ppm, n):
    """+-200 ppm is both stations at the standard's limit (100 ppm each), 1526 bytes the longest
    frame. Edges jitter by +-5 ns; no sample may come closer than 2 ns to an edge."""
    rng = random.Random(wire + ppm)
    for k in range(n):
        ok, r, margin = trial(rng, wire, ppm, 5.0)
        assert ok, (k, r)
        assert margin > 2.0


def test_receive_idle_high_iss():
    """A line receiver whose output rests high instead of low."""
    rng = random.Random(12)
    for k in range(12):
        f = with_fcs(rng.randbytes(rng.choice([60, 61, 200])))
        t0 = 15000 + rng.uniform(0, 2000)
        ev = station(f, rng, t0, rng.choice([-200, 200]), 5.0)
        # high before the first bit, whose first half is low, and high after the last
        ev = [(0, 1), (t0 + rng.uniform(-5, 5), 0)] + ev[:-1]
        p = run_line(ev, rng.uniform(0, NS), want=1)
        assert (result(p), p.bytes("frame", len(f))) == (len(f) - 4, f), k


def test_receive_needs_the_tracking():
    """The simple receiver (one port, never corrected) for comparison: at 100 ppm it is good for
    minimum frames only, at 200 ppm not even for these."""
    assert 72 <= single_port(5000, 100).min() // 16 < 150
    assert single_port(5000, 200).min() // 16 < 72


def frames_on_line(rng, bodies, gap_ns, ppm=0.0, jitter=5.0, t0=20000.0, **kw):
    ev, ends = [], []
    for b in bodies:
        ev += station(b, rng, t0, ppm, jitter, **kw)
        ends.append(ev[-1][0])
        t0 = ends[-1] + gap_ns
    return ev, ends


def collect(got):
    def each(p, ns):
        r = result(p)
        got.append((r, p.bytes("frame", r + 4) if r > 0 else b"", ns))
    return each


def test_receive_a_sequence_iss():
    """Good frames of many sizes, a damaged one, one too short, link pulses and noise between
    them: every good frame arrives, everything else is an error or nothing."""
    rng = random.Random(8)
    good = [with_fcs(rng.randbytes(n)) for n in (60, 61, 200, 62, 700, 63)]
    bad = bytearray(good[2])
    bad[77] ^= 4
    runt = with_fcs(rng.randbytes(40))
    seq = [good[0], good[1], bytes(bad), good[2], runt, good[3], good[4], good[5]]
    ev, ends = frames_on_line(rng, seq, 1_200_000, ppm=-150)
    extra = []
    for e in ends[:-1]:                       # after each frame: a link pulse, then noise
        t = e + 700_000
        extra += [(t, 1), (t + 100, 0)]
        t += 100_000
        for _ in range(rng.randrange(3, 40)):
            t += rng.uniform(20, 900)
            extra.append((t, 1))
            t += rng.uniform(20, 900)
            extra.append((t, 0))
    got = []
    p = run_line(sorted(ev + extra), 3.0, each=collect(got), timeout=30_000)
    frames = [f for r, f, _ in got if r > 0]
    assert frames == good
    assert all(r == -3 for r, f, _ in got if r <= 0) and sum(r <= 0 for r, _, _ in got) >= 2
    assert p.word("timeouts") >= 1 and p.m.status[0] == RUNNING


def test_receive_back_to_back_iss():
    """Two frames with the minimum gap: the first is received, the second is lost (the program is
    checking the first), the third, 0.1 ms later, is received."""
    rng = random.Random(9)
    f = [with_fcs(rng.randbytes(60)) for _ in range(3)]
    a, ends = frames_on_line(rng, f[:2], 9600)
    b, _ = frames_on_line(rng, f[2:], 0, t0=ends[1] + 100_000)
    got = []
    run_line(a + b, 0.0, each=collect(got), until=300_000)
    assert [d for r, d, _ in got if r > 0] == [f[0], f[2]]


def test_receive_then_answer_iss():
    """echo = 1: the frame goes back with the addresses swapped, from the ports that received
    it; the transmit model finds nothing wrong, link pulses included. (Pulses 0.2 ms apart here;
    one that falls due during a reception waits for its end, hence the limit of 0.5 ms. At real
    size: 16 ms + at most 2 ms, limit 24.)"""
    rng = random.Random(10)
    f = with_fcs(rng.randbytes(99))
    p = Prog("eth_rx")
    rx, last = Eth10Receiver(NS, link_ms=(.05, .5)), [None]
    rx.edge(0, 0, 0)
    step = p.m.step

    def spy():
        step()
        v = p.m.pad_val & 3
        if v != last[0]:
            rx.edge(p.m.cycle - 1, v & 1, v >> 1)
            last[0] = v
    p.m.step = spy
    ev, ends = frames_on_line(rng, [f, f], 400_000, ppm=100)
    run_line(ev, 5.0, prog=p, echo=1, link_cycles=12000, until=900_000)
    r = rx.decode(p.m.cycle)
    assert r.errors == [] and len(r.pulses) >= 2 and p.word("echo_errors") == 0
    assert [x.data for x in r.frames] == [with_fcs(f[6:12] + f[:6] + f[12:-4])] * 2
    assert r.frames[0].t_start > ends[0] + 9600                      # keeps the gap
