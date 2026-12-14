#!/usr/bin/env python3
"""Per-module summary of a Verilator coverage file (made by scripts/coverage.sh).

    python scripts/coverage_report.py merged.dat [--src src] [--uncovered]

Counts the coverage points of the RTL in src/ only (not the bench or the SRAM models):
  line   = Verilator line/block points (each if/else/case arm and each straight-line block)
  toggle = one point per signal bit and direction (0->1, 1->0)
  expr   = Verilator expression coverage: each listed combination of the terms of a boolean
           expression (only the combinations that decide the result)
Instances of one module are merged (a point counts as hit if any instance hit it), and so are
the different benches (tb_core, tb, tb_crc), whose hierarchies differ.
With --uncovered, lists every unhit line point (with its source text) and every signal with
bits that never toggled.
"""
import argparse
import collections
import os
import re


def parse(path):
    pts = collections.defaultdict(int)
    with open(path, "rb") as fh:
        for raw in fh:
            if not raw.startswith(b"C '"):
                continue
            key, _, cnt = raw.decode("utf-8", "replace").rstrip("\n").rpartition("' ")
            fields = dict(kv.split("\x02", 1) for kv in key[3:].split("\x01") if "\x02" in kv)
            page = fields.get("page", "")
            kind, _, module = page.partition("/")
            # the same point in a different hierarchy (bench) is the same point
            ident = (kind, module, fields.get("f", ""), int(fields.get("l", 0)),
                     fields.get("n", ""), fields.get("o", ""), fields.get("S", ""))
            pts[ident] += int(cnt)
    return pts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dat")
    ap.add_argument("--src", default=os.path.join(os.path.dirname(__file__), "..", "src"))
    ap.add_argument("--uncovered", action="store_true")
    a = ap.parse_args()
    src = os.path.realpath(a.src)
    pts = parse(a.dat)
    stats = collections.defaultdict(lambda: [0] * 6)  # line, toggle, expr: hit/total each
    miss_line = collections.defaultdict(list)
    miss_expr = collections.defaultdict(list)
    miss_tog = collections.defaultdict(lambda: collections.defaultdict(list))
    for (kind, module, f, line, col, o, span), cnt in pts.items():
        if os.path.dirname(os.path.realpath(f)) != src:
            continue
        s = stats[module]
        if kind == "v_line":
            s[1] += 1
            s[0] += cnt > 0
            if not cnt:
                miss_line[module].append((f, line, o, span))
        elif kind == "v_toggle":
            s[3] += 1
            s[2] += cnt > 0
            if not cnt:
                m = re.match(r"(.*?)(\[\d+\])?:(.*)", o)
                miss_tog[module][m.group(1)].append((m.group(2) or "") + m.group(3))
        elif kind == "v_expr":
            s[5] += 1
            s[4] += cnt > 0
            if not cnt:
                miss_expr[module].append((f, line, o, span))

    def pct(h, t):
        return f"{100.0 * h / t:5.1f}% ({h}/{t})" if t else "   -  "

    tot = [0] * 6
    print(f"{'module':14s} {'line/block':>22s} {'toggle':>22s} {'expression':>22s}")
    for mod in sorted(stats):
        s = stats[mod]
        tot = [x + y for x, y in zip(tot, s)]
        print(f"{mod:14s} {pct(s[0], s[1]):>22s} {pct(s[2], s[3]):>22s} {pct(s[4], s[5]):>22s}")
    print(f"{'TOTAL':14s} {pct(tot[0], tot[1]):>22s} {pct(tot[2], tot[3]):>22s} "
          f"{pct(tot[4], tot[5]):>22s}")
    if not a.uncovered:
        return
    cache = {}
    for what, miss in (("line/block points", miss_line), ("expression terms", miss_expr)):
        for mod in sorted(miss):
            print(f"\n== {mod}: unhit {what}")
            for f, line, o, span in sorted(miss[mod], key=lambda x: x[1]):
                if f not in cache:
                    with open(f) as fh:
                        cache[f] = fh.read().split("\n")
                text = cache[f][line - 1].strip() if line <= len(cache[f]) else ""
                print(f"  {os.path.basename(f)}:{line:<4d} [{o}]  {text[:80]}")
    for mod in sorted(miss_tog):
        print(f"\n== {mod}: signals with untoggled bits")
        for sig, bits in sorted(miss_tog[mod].items()):
            short = ", ".join(sorted(bits)[:8]) + (" ..." if len(bits) > 8 else "")
            print(f"  {sig:28s} {len(bits):3d} missing: {short}")


if __name__ == "__main__":
    main()
