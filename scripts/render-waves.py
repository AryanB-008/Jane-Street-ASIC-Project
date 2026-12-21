#!/usr/bin/env python3
"""Draw simple waveform pictures (SVG, and PNG if cairosvg is installed) from the VCD files
that the cocotb benches write for sigrok (one cycle per VCD time unit, e.g.
test/sim_build/all_four_vcd/*.vcd, test/sim_build/protocols_vcd/*.vcd).

No plotting library needed; used for the demo video and the docs (docs/demo/img/).

    python3 scripts/render-waves.py OUT.svg --title T [--from C0 --to C1] \
        ROW [ROW ...]

ROW is FILE:SIGNAL[:LABEL[:SHIFT]]; SHIFT (cycles, may be negative) moves that signal in time
(used to line up a waveform rebuilt from sniffer time stamps with the pad recording).
--uart LABEL:PERIOD decodes 8N1 bytes on that row (bit period in cycles) and writes them
above the trace. --mhz F labels the time axis in microseconds at F MHz (default 60).
The PNG is written next to the SVG when `import cairosvg` works (tools/tt-venv has it).
"""
import argparse
import os
import sys


def read_vcd(path):
    """{signal name: [(time, value), ...]} for 1-bit signals of a simple VCD."""
    ids, names, waves, t = {}, [], {}, 0
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            if line.startswith("$var"):
                parts = line.split()
                ids[parts[3]] = parts[4]
                waves[parts[4]] = []
            elif line.startswith("#"):
                t = int(line[1:])
            elif line[0] in "01xzXZ" and line[1:] in ids:
                waves[ids[line[1:]]].append((t, 1 if line[0] == "1" else 0))
    return waves


def level_at(wave, t):
    v = wave[0][1] if wave else 0
    for tt, vv in wave:
        if tt > t:
            break
        v = vv
    return v


def decode_uart(wave, period, t0, t1):
    """8N1 bytes (start time, byte) found on a UART line, sampled at bit centres."""
    out, t = [], t0
    edges = [tt for tt, v in wave if v == 0 and t0 <= tt <= t1]
    i = 0
    while i < len(edges):
        s = edges[i]
        if s < t or level_at(wave, s - 1) != 1:
            i += 1
            continue
        b = 0
        for k in range(8):
            b |= level_at(wave, s + (k + 1) * period + period // 2) << k
        if level_at(wave, s + 9 * period + period // 2) == 1:
            out.append((s, b))
            t = s + 10 * period
        i += 1
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out")
    ap.add_argument("rows", nargs="+")
    ap.add_argument("--title", default="")
    ap.add_argument("--from", dest="t0", type=int)
    ap.add_argument("--to", dest="t1", type=int)
    ap.add_argument("--uart", action="append", default=[])
    ap.add_argument("--mhz", type=float, default=60.0)
    ap.add_argument("--width", type=int, default=1400)
    a = ap.parse_args()

    cache, rows = {}, []
    for spec in a.rows:
        f, sig, *rest = spec.split(":")
        label = rest[0] if rest and rest[0] else sig
        shift = int(rest[1]) if len(rest) > 1 else 0
        if f not in cache:
            cache[f] = read_vcd(f)
        if sig not in cache[f]:
            sys.exit(f"{f}: no signal {sig} (has {', '.join(cache[f])})")
        rows.append((label, [(t + shift, v) for t, v in cache[f][sig]]))
    t0 = a.t0 if a.t0 is not None else min(w[0][0] for _, w in rows if w)
    t1 = a.t1 if a.t1 is not None else max(w[-1][0] for _, w in rows if w)
    uart = {}
    for u in a.uart:
        lab, per = u.rsplit(":", 1)
        uart[lab] = int(per)

    left, right, top, rh, gap = 150, 20, 50, 34, 26
    W = a.width
    H = top + len(rows) * (rh + gap) + 50
    pw = W - left - right
    x = lambda t: left + (t - t0) * pw / max(1, t1 - t0)
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
         f'font-family="DejaVu Sans, Arial, sans-serif">',
         f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
         f'<text x="{left}" y="28" font-size="18" font-weight="bold" fill="#111">{a.title}</text>']
    colours = ["#1f5fbf", "#c2410c", "#15803d", "#7e22ce", "#b91c1c", "#0e7490", "#a16207", "#334155"]
    for i, (label, wave) in enumerate(rows):
        y0 = top + i * (rh + gap) + gap
        hi, lo = y0, y0 + rh
        c = colours[i % len(colours)]
        o.append(f'<text x="{left - 10}" y="{(hi + lo) / 2 + 5}" font-size="15" text-anchor="end" fill="#111">{label}</text>')
        o.append(f'<line x1="{left}" y1="{lo + gap / 2}" x2="{W - right}" y2="{lo + gap / 2}" stroke="#e5e7eb"/>')
        v = level_at(wave, t0)
        pts = [(x(t0), lo if v == 0 else hi)]
        for t, nv in wave:
            if t <= t0 or t > t1:
                continue
            xx = x(t)
            pts.append((xx, lo if v == 0 else hi))
            pts.append((xx, lo if nv == 0 else hi))
            v = nv
        pts.append((x(t1), lo if v == 0 else hi))
        o.append(f'<polyline fill="none" stroke="{c}" stroke-width="1.6" points="'
                 + " ".join(f"{px:.1f},{py:.1f}" for px, py in pts) + '"/>')
        if label in uart:
            p = uart[label]
            for s, b in decode_uart(wave, p, t0, t1):
                xa, xb = x(s), x(s + 10 * p)
                if xb > W - right:
                    break
                ch = chr(b) if 32 < b < 127 and chr(b) not in "<>&" else f"0x{b:02X}"
                o.append(f'<rect x="{xa:.1f}" y="{hi - 18}" width="{xb - xa:.1f}" height="15" fill="#fef3c7" stroke="#d97706" stroke-width="0.6"/>')
                o.append(f'<text x="{(xa + xb) / 2:.1f}" y="{hi - 6}" font-size="11" text-anchor="middle" fill="#78350f">{ch}</text>')
    ya = H - 30
    o.append(f'<line x1="{left}" y1="{ya}" x2="{W - right}" y2="{ya}" stroke="#555"/>')
    for k in range(11):
        t = t0 + (t1 - t0) * k / 10
        xx = x(t)
        o.append(f'<line x1="{xx:.1f}" y1="{ya}" x2="{xx:.1f}" y2="{ya + 5}" stroke="#555"/>')
        o.append(f'<text x="{xx:.1f}" y="{ya + 18}" font-size="11" text-anchor="middle" fill="#333">'
                 f'{(t - t0) / a.mhz:.1f} us</text>')
    o.append(f'<text x="{W - right}" y="{top - 4}" font-size="11" text-anchor="end" fill="#555">'
             f'cycles {t0}..{t1} of the simulation; time at {a.mhz:g} MHz</text>')
    o.append("</svg>")
    with open(a.out, "w") as fh:
        fh.write("\n".join(o) + "\n")
    print("wrote", a.out)
    try:
        import cairosvg
    except ImportError:
        return
    png = os.path.splitext(a.out)[0] + ".png"
    cairosvg.svg2png(url=a.out, write_to=png)
    print("wrote", png)


if __name__ == "__main__":
    main()
