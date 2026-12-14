#!/usr/bin/env python3
"""Count global-routing guides that lie over the SRAM macros (per layer, and how many are
'crossings' = guide boxes wider than tall on a vertical layer or spanning the macro).
usage: guides_over_macros.py after_grt.guide [x0,y0,x1,y1 ...]  (um; default: the two SRAMs)"""
import sys
from collections import Counter

boxes = [(3.36, 3.78, 420.0, 340.24), (430.48, 3.78, 847.12, 340.24)]
if len(sys.argv) > 2:
    boxes = [tuple(float(v) for v in a.split(",")) for a in sys.argv[2:]]
inside = Counter()
nets = Counter()
examples = []
net = None
for line in open(sys.argv[1]):
    s = line.split()
    if len(s) == 1 and s[0] not in "()":
        net = s[0]
        continue
    if len(s) != 5:
        continue
    x0, y0, x1, y1 = (int(v) / 1000 for v in s[:4])
    layer = s[4]
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    for i, (a, b, c, d) in enumerate(boxes):
        # guide gcell fully inside the macro (not just touching the pin edge band)
        if a + 8 <= cx <= c - 8 and b <= cy <= d - 8:
            inside[(i, layer)] += 1
            nets[net] += 1
            if len(examples) < 15:
                examples.append((net, layer, x0, y0, x1, y1))
print("guides inside macros (macro index, layer): count")
for k, v in sorted(inside.items()):
    print(" ", k, v)
print("nets with guides inside macros:", len(nets))
for e in examples:
    print("  ", e)
