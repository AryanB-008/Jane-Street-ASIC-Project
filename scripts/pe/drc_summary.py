#!/usr/bin/env python3
"""Summarise an OpenROAD detailed-routing DRC report (detailed_route -output_drc):
violations per type and layer, what the other side of each short/spacing is (power net,
the same net pair class, ...), and where Metal4 violations sit (over an SRAM macro or not,
next to a power stripe or not, in a coarse x/y histogram).
  drc_summary.py <file.drc> [macro boxes as x0,y0,x1,y1 ...]"""
import collections, re, sys

text = open(sys.argv[1]).read()
macros = [tuple(map(float, m.split(","))) for m in sys.argv[2:]]
viols = []
for blk in re.split(r"\n(?=\s*violation type:)", text):
    t = re.search(r"violation type: (.*)", blk)
    b = re.search(r"bbox = \( ([\d.]+), ([\d.]+) \) - \( ([\d.]+), ([\d.]+) \) on Layer (\S+)", blk)
    s = re.search(r"srcs: (.*)", blk)
    if t and b:
        viols.append((t.group(1).strip(), b.group(5), tuple(map(float, b.group(1, 2, 3, 4))),
                      s.group(1).split() if s else []))
print(f"{len(viols)} violations")
c = collections.Counter((t, l) for t, l, _, _ in viols)
for (t, l), n in c.most_common(12):
    print(f"  {t:20s} {l:8s} {n}")


def kind(srcs):
    k = []
    for s in srcs:
        n = s.split(":", 1)[-1]
        if n in ("VPWR", "VGND"):
            k.append("power")
        elif s.startswith("inst:") or s.startswith("obs:") or "RM_IHPSG13" in s or "u_mem" in s:
            k.append("macro/inst")
        elif s.startswith("bterm:") or s.startswith("pin:"):
            k.append("pin")
        else:
            k.append("signal")
    return "+".join(sorted(k))


for layer in ("Metal4", "Metal3", "Metal2"):
    vs = [v for v in viols if v[1] == layer]
    if not vs:
        continue
    print(f"\n{layer}: {len(vs)}  by sources: " +
          ", ".join(f"{k} {n}" for k, n in collections.Counter(kind(v[3]) for v in vs).most_common(6)))
    over = sum(1 for _, _, (x0, y0, x1, y1), _ in vs
               if any(mx0 <= x0 and x1 <= mx1 and my0 <= y0 and y1 <= my1 for mx0, my0, mx1, my1 in macros))
    print(f"  inside macro boxes: {over}")
    hx = collections.Counter(int(((x0 + x1) / 2) // 100) for _, _, (x0, _, x1, _), _ in vs)
    hy = collections.Counter(int(((y0 + y1) / 2) // 100) for _, _, (_, y0, _, y1), _ in vs)
    print("  x histogram (100 um bins): " + " ".join(f"{k * 100}:{hx[k]}" for k in sorted(hx)))
    print("  y histogram (100 um bins): " + " ".join(f"{k * 100}:{hy[k]}" for k in sorted(hy)))
    print("  sample sources: " + " | ".join(" ".join(v[3][:2]) for v in vs[:5]))
