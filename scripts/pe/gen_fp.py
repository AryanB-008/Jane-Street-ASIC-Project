#!/usr/bin/env python3
"""Write a floorplan DEF for scripts/place-estimate.sh: the TT 8x4 die, standard-cell rows cut
around the SRAM macros (10 um halo, like LibreLane's CutRows), tracks and the I/O pins copied
from a CI run's DEF, and the macros FIXED at the given locations.
  gen_fp.py <ci.def> <sram_lef_dir> <out.def> inst:cell:x:y:orient ...
Prints the row (placeable) area in um^2."""
import math, re, sys

DIE = (1724.16, 710.64)
CORE = (2.88, 3.78, 1721.28, 706.86)
SITE_W, SITE_H, HALO, DBU = 0.48, 3.78, 10.0, 1000

ci, lefdir, out, specs = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:]
text = open(ci).read()


def size(cell):
    lef = open(f"{lefdir}/{cell}.lef").read()
    m = re.search(r"MACRO\s+%s\b.*?SIZE\s+([\d.]+)\s+BY\s+([\d.]+)" % re.escape(cell), lef, re.S)
    return float(m.group(1)), float(m.group(2))


macros = []
for s in specs:
    inst, cell, x, y, orient = s.split(":")
    w, h = size(cell)
    macros.append((inst, cell, float(x), float(y), orient, w, h))

rows, row_area = [], 0.0
nrows = int(round((CORE[3] - CORE[1]) / SITE_H))
for k in range(nrows):
    y0 = CORE[1] + k * SITE_H
    y1 = y0 + SITE_H
    orient = "N" if k % 2 == 0 else "FS"
    blocked = sorted((x - HALO, x + w + HALO) for _, _, x, y, _, w, h in macros
                     if y - HALO < y1 - 1e-6 and y + h + HALO > y0 + 1e-6)
    free, cur = [], CORE[0]
    for bx0, bx1 in blocked:
        if bx0 > cur:
            free.append((cur, bx0))
        cur = max(cur, bx1)
    if cur < CORE[2]:
        free.append((cur, CORE[2]))
    j = 0
    for fx0, fx1 in free:
        n0 = math.ceil(round((fx0 - CORE[0]) / SITE_W, 6))
        n1 = math.floor(round((fx1 - CORE[0]) / SITE_W, 6))
        if n1 - n0 < 1:
            continue
        xs = CORE[0] + n0 * SITE_W
        name = f"ROW_{k}" if len(free) == 1 else f"ROW_{k}_{j}"
        rows.append(f"ROW {name} CoreSite {round(xs*DBU)} {round(y0*DBU)} {orient} "
                    f"DO {n1-n0} BY 1 STEP {round(SITE_W*DBU)} 0 ;")
        row_area += (n1 - n0) * SITE_W * SITE_H
        j += 1

tracks = re.findall(r"^TRACKS .*;$", text, re.M)
pins = re.search(r"^PINS \d+ ;.*?^END PINS$", text, re.M | re.S).group(0)
design = re.search(r"^DESIGN (\S+) ;", text, re.M).group(1)
comps = [f"    - {i} {c} + FIXED ( {round(x*DBU)} {round(y*DBU)} ) {o} ;"
         for i, c, x, y, o, _, _ in macros]
with open(out, "w") as f:
    f.write(f'VERSION 5.8 ;\nDIVIDERCHAR "/" ;\nBUSBITCHARS "[]" ;\nDESIGN {design} ;\n'
            f"UNITS DISTANCE MICRONS {DBU} ;\n"
            f"DIEAREA ( 0 0 ) ( {round(DIE[0]*DBU)} {round(DIE[1]*DBU)} ) ;\n")
    f.write("\n".join(rows) + "\n" + "\n".join(tracks) + "\n")
    f.write(f"COMPONENTS {len(comps)} ;\n" + "\n".join(comps) + "\nEND COMPONENTS\n")
    f.write(pins + "\nEND DESIGN\n")
print(f"{row_area:.1f}")
