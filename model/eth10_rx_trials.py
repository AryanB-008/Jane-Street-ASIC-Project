#!/usr/bin/env python
"""How well does the chip receive 10BASE-T? Many random trials on the ISS.

Each trial runs the real program (sw/examples/eth_rx.c, eth10_recv()) on one random frame whose
signal comes from the standard (test/models/eth10_rx.py line_signal()), sent by a station with
its own clock: a frequency offset in ppm, a random phase against the chip's clock, and an
independent uniform jitter on every edge. A trial counts only if length and every byte are
right. "margin" is the smallest distance in time between any sample and any edge of the line.

    python model/eth10_rx_trials.py --jobs 6 72:200:5:1000 1526:100:5:100 ...
        wire bytes (72..1526, incl. preamble and FCS; r = random) : ppm (+-, sign random;
        uN = uniform in +-N) : jitter in +-ns : trials
    python model/eth10_rx_trials.py --single-port 100000
        the simple receiver for comparison (one port, started by the first edge, never
        corrected; port rules only, no program): the longest frame without an error
"""
import argparse
import os
import random
import sys
import zlib
from concurrent.futures import ProcessPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "tests"), os.path.join(HERE, "..", "test")]

from test_protocols_iss import Prog, symbol  # noqa: E402
from models.eth10_rx import line_signal  # noqa: E402
from metronome import ports  # noqa: E402
from metronome.iss import DMEM_BASE, HALT_EBREAK  # noqa: E402

T = 1000 / 60                    # ns per chip cycle
RD = 1 << 9                      # uio[2]


def with_fcs(b):
    return b + zlib.crc32(b).to_bytes(4, "little")


def station(frame, rng, t0, ppm=0.0, jitter=0.0, **kw):
    """The line receiver's output for one frame that starts at t0: [(ns, level)]."""
    out, last = [], 0
    for t, p, _ in line_signal(frame, **kw):
        if p != last:
            out.append((t0 + t * (1 + ppm * 1e-6) + rng.uniform(-jitter, jitter), p))
            last = p
    return out


def run_line(events, phase, prog=None, until=3e6, each=None, **settings):
    """Run eth_rx with the line `events` [(ns, level)] on RD until it stops, or `until` ns after
    the last event. each(prog, ns) is called after every received frame. Returns the Prog."""
    p = prog or Prog("eth_rx")
    for k, v in settings.items():
        p.set_word(k, v)
    m, i, level, seen = p.m, 0, 0, 0
    count = (symbol(p.elf, "count") - DMEM_BASE) // 4
    m.enable(1)
    end = events[-1][0] + until
    while m.status[0] == 0 and m.cycle * T < end:
        now = m.cycle * T + phase
        while i < len(events) and events[i][0] <= now:
            level = events[i][1]
            i += 1
        m.gpio_in = RD if level else 0
        m.step()
        if m.dmem[count] != seen:
            seen = m.dmem[count]
            if each:
                each(p, m.cycle * T)
    return p


def result(p):
    r = p.word("result")
    return r - (1 << 32) if r >> 31 else r


def trial(rng, wire, ppm, jitter):
    """One random frame. Returns (received correctly, result, margin in ns)."""
    f = with_fcs(rng.randbytes(wire - 12))
    phase = rng.uniform(0, T)
    ev = station(f, rng, 15000 + rng.uniform(0, 2000), ppm, jitter)
    starts, orig = [], ports.Port.write

    def spy(self, off, v, n):
        act = orig(self, off, v, n)
        if off == ports.START_AT:
            starts.append(v)
        return act
    ports.Port.write = spy
    try:
        p = run_line(ev, phase, want=1)
    finally:
        ports.Port.write = orig
    r = result(p)
    ok = (p.m.status[0] == HALT_EBREAK and r == len(f) - 4 and p.word("good") == 1
          and p.bytes("frame", len(f)) == f)
    s = (np.array(starts)[:, None] + 6 * np.arange(32) + 3).ravel() * T + phase
    e = np.array([t for t, _ in ev[:-1]])
    s = s[(s > e[0]) & (s < e[-1])]
    j = np.searchsorted(e, s)
    return ok, r, float(np.minimum(s - e[j - 1], e[j] - s).min())


def batch(job):
    spec, seed, n = job
    wire, ppm, jit = spec.split(":")[:3]
    rng = random.Random(f"{spec}/{seed}")
    bad, margin = [], 1e9
    for _ in range(n):
        x = (rng.uniform(-float(ppm[1:]), float(ppm[1:])) if ppm[0] == "u"
             else rng.choice((-1, 1)) * float(ppm))
        w = rng.randrange(72, 1527) if wire == "r" else int(wire)
        ok, r, m = trial(rng, w, x, float(jit))
        margin = min(margin, m)
        if not ok:
            bad.append((w, round(x, 1), r))
    return spec, n, bad, margin


def single_port(n, ppm, jitter=5.0, nbytes=400, seed=1):
    """One port, PERIOD 3, start on event at the first edge (seen in cycle E): sample i in cycle
    E + 4 + 3 i. Returns for each of n stations the half-bit with the first wrong sample."""
    rng = np.random.default_rng(seed)
    half, first = nbytes * 16, []
    for a in range(0, n, 2000):
        k = min(2000, n - a)
        x = ppm * rng.choice([-1.0, 1.0], k)
        edge = np.arange(half + 1) * 50 * (1 + x[:, None] * 1e-6)
        edge += rng.uniform(-jitter, jitter, edge.shape)
        phase = rng.uniform(0, T, k)
        e = np.ceil((edge[:, 1] - phase) / T)      # edge 1: middle of the first bit
        s = (e[:, None] + 4 + 3 * np.arange(half - 2)) * T + phase[:, None]
        bad = (s <= edge[:, 2:half]) | (s >= edge[:, 3:half + 1])
        first.append(np.where(bad.any(1), bad.argmax(1) + 2, half))
    return np.concatenate(first)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("spec", nargs="*")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--single-port", type=int, metavar="N")
    a = ap.parse_args()
    if a.single_port:
        for ppm in (50, 100, 200):
            b = single_port(a.single_port, ppm, seed=a.seed) // 16
            print("one port, +-%d ppm, +-5 ns: longest frame without an error in %d trials: %d "
                  "bytes on the wire; 72-byte frames wrong: %d, 200-byte: %d"
                  % (ppm, a.single_port, b.min(), (b < 72).sum(), (b < 200).sum()), flush=True)
    jobs = []
    for spec in a.spec:
        n = int(spec.split(":")[3])
        step = max(1, min(100, n // a.jobs))
        jobs += [(spec, a.seed * 100000 + i, min(step, n - i)) for i in range(0, n, step)]
    total = {s: [0, [], 1e9] for s in a.spec}
    with ProcessPoolExecutor(a.jobs) as ex:
        for spec, n, bad, margin in ex.map(batch, jobs):
            t = total[spec]
            t[0] += n
            t[1] += bad
            t[2] = min(t[2], margin)
            if t[0] == int(spec.split(":")[3]):
                print("%s: %d trials, %d wrong %s, smallest margin %.2f ns"
                      % (spec, t[0], len(t[1]), t[1][:3], t[2]), flush=True)


if __name__ == "__main__":
    main()
