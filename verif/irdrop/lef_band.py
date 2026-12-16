#!/usr/bin/env python3
"""Check the IHP 1P_1024x32 SRAM LEF's Metal4 obstruction "band" against the macro GDS and
write a patched LEF for the separate IR-drop analysis.

The LEF has, per power-column triple, a full-height Metal4 OBS column pair plus one short
rectangle (y 39.085-45.205) that bridges the pair. PSM (analyze_power_grid / check_power_grid)
treats our VPWR stripe crossing that rectangle as a short (PSM-0069). This script:
  1. reads every Metal4 OBS rectangle of the LEF;
  2. selects the band rectangles (height < 10 um);
  3. intersects each with the GDS Metal4 (50/0 drawing + 50/2 pin), and with the full-height
     OBS columns, and reports what metal really exists inside the band;
  4. writes a patched LEF in which each band rectangle is replaced by exactly the GDS Metal4
     it contains (merged, as rectangles) -- i.e. obstruction removed ONLY where the GDS has
     no Metal4.
Usage: lef_band.py <sram.lef> <sram.gds> <out_patched.lef> <out_report.txt>
Run with tools/klayout-env/bin/python -I.
"""
import re
import sys

import klayout.db as db

lef_in, gds_in, lef_out, rpt_out = sys.argv[1:5]
text = open(lef_in).read()

# --- locate the Metal4 OBS block ----------------------------------------------------------
obs_start = text.index("\n  OBS")
obs_end = text.index("\n  END", obs_start)
obs = text[obs_start:obs_end]
m4_hdr = re.search(r"\n\s*LAYER Metal4[^\n]*\n", obs)
nxt = re.search(r"\n\s*LAYER ", obs[m4_hdr.end():])
m4_body_end = m4_hdr.end() + (nxt.start() if nxt else len(obs) - m4_hdr.end())
m4_body = obs[m4_hdr.end():m4_body_end]
rect_re = re.compile(r"^(\s*)RECT ([\d.]+) ([\d.]+) ([\d.]+) ([\d.]+) ;\s*$", re.M)
rects = [(m.group(0), tuple(float(v) for v in m.groups()[1:])) for m in rect_re.finditer(m4_body)]
band = [r for r in rects if r[1][3] - r[1][1] < 10]
cols = [r for r in rects if r[1][3] - r[1][1] >= 10]

# --- GDS Metal4 ---------------------------------------------------------------------------
ly = db.Layout()
ly.read(gds_in)
top = ly.top_cell()
dbu = ly.dbu
m4 = db.Region()
for li in ly.layer_indexes():
    info = ly.get_info(li)
    if info.layer == 50 and info.datatype in (0, 2):
        m4 += db.Region(top.begin_shapes_rec(li))
m4.merge()
def box(r):
    return db.Box(round(r[0] / dbu), round(r[1] / dbu), round(r[2] / dbu), round(r[3] / dbu))
colreg = db.Region([box(c[1]) for c in cols]).merged()

out = []
w = out.append
w(f"SRAM LEF: {lef_in}\nSRAM GDS: {gds_in} (Metal4 = GDS 50/0 + 50/2)")
w(f"Metal4 OBS rectangles: {len(rects)} ({len(cols)} full-height columns, {len(band)} band rectangles)")
w("")
w("band rectangle (macro um)          | GDS Metal4 inside band | of it outside the full-height OBS columns")
replace = {}
tot_free = 0.0
for line, r in band:
    b = db.Region(box(r))
    inside = (m4 & b).merged()
    outside_cols = (inside - colreg).merged()
    area_b = b.area() * dbu * dbu
    area_m = inside.area() * dbu * dbu
    area_o = outside_cols.area() * dbu * dbu
    tot_free += area_b - area_m
    w(f"{r[0]:7.3f} {r[1]:7.3f} {r[2]:7.3f} {r[3]:7.3f} | {area_m:8.3f} um2 of {area_b:7.3f} | {area_o:7.3f} um2")
    indent = re.match(r"^(\s*)", line).group(1)
    new_lines = []
    for p in inside.each():
        for bx in db.Region(p).decompose_trapezoids_to_region().each():
            bb = bx.bbox().to_dtype(dbu)
            new_lines.append(f"{indent}RECT {bb.left:.3f} {bb.bottom:.3f} {bb.right:.3f} {bb.top:.3f} ;")
    replace[line] = "\n".join(new_lines)
w("")
w(f"Band area with no GDS Metal4 (obstruction removed in the patched LEF): {tot_free:.2f} um2")
w("Patched LEF: each band rectangle replaced by the GDS Metal4 rectangles inside it.")

new_body = m4_body
for line, rep in replace.items():
    new_body = new_body.replace(line + "\n", (rep + "\n") if rep else "", 1)
patched = text[:obs_start] + obs[:m4_hdr.end()] + new_body + obs[m4_body_end:] + text[obs_end:]
open(lef_out, "w").write(patched)
open(rpt_out, "w").write("\n".join(out) + "\n")
print("\n".join(out))
