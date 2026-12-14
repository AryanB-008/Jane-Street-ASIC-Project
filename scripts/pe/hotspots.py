#!/usr/bin/env python3
"""Map global-routing congestion to RTL modules, from a scripts/route-estimate.sh output dir.
  hotspots.py <out_dir> [depth]
Reads <out_dir>/route.guide (per-net gcell boxes per layer) and insts.txt (instance, master,
bbox, nets). Every net gets a module label: its own hierarchical name cut to <depth> levels
(default 3, e.g. u_top.u_core.u_rf) or, for synthesis-made names (_123_), the majority label of
the instances it connects (an instance's label = majority of its named nets'). Prints:
  - routing demand (guide gcells) per layer and module, with wirelength share;
  - the hottest Metal3 / Metal2 gcells (demand / capacity), and which modules' nets use them;
  - a coarse ASCII heat map of Metal3 demand over the die (pins are on the top edge).
Capacity per gcell = tracks across it x (1 - 0.3 GRT adjustment); the PDN is not subtracted,
so the ratios read high where the Metal4 stripes and their via stacks sit (they are uniform)."""
import collections, re, sys

out = sys.argv[1]
depth = int(sys.argv[2]) if len(sys.argv) > 2 else 3   # 0: whole signal name, bit index dropped
DBU = 1000
PITCH = {"Metal2": 0.48, "Metal3": 0.42, "Metal4": 0.48}
DIR = {"Metal2": "V", "Metal3": "H", "Metal4": "V"}


def label_of(name):
    n = name.lstrip("\\")
    if n.startswith("_") or "." not in n:
        return None
    parts = re.split(r"\.", re.sub(r"\\?\[\d+\\?\]", "", n))
    if depth == 0:
        return ".".join(p for p in parts if not p.startswith("genblk"))
    parts = [p for p in parts[:-1] if not p.startswith("genblk") and not p.startswith("g_")]
    return ".".join(parts[:depth]) if parts else None


# --- instances and net labels
insts = []
net_insts = collections.defaultdict(list)
for line in open(f"{out}/insts.txt"):
    f = line.split()
    name, master = f[0], f[1]
    x0, y0, x1, y1 = map(int, f[2:6])
    nets = f[6:]
    insts.append((name, master, (x0 + x1) // 2, (y0 + y1) // 2, nets))
    for n in nets:
        net_insts[n].append(len(insts) - 1)
net_label = {n: label_of(n) for n in net_insts}
inst_label = [None] * len(insts)
for _ in range(4):   # propagate labels through synthesis-made nets
    for i, (_, master, _, _, nets) in enumerate(insts):
        c = collections.Counter(net_label[n] for n in nets if net_label.get(n))
        if c:
            inst_label[i] = c.most_common(1)[0][0]
        elif "RM_IHPSG13" in master:
            inst_label[i] = "SRAM"
    for n, ii in net_insts.items():
        if net_label[n] is None:
            c = collections.Counter(inst_label[i] for i in ii if inst_label[i])
            if c:
                net_label[n] = c.most_common(1)[0][0]

# --- guides
guides = collections.defaultdict(list)   # layer -> (net, box)
cur = None
with open(f"{out}/route.guide") as g:
    for line in g:
        s = line.split()
        if not s:
            continue
        if len(s) == 1 and s[0] not in "()":
            cur = s[0]
        elif len(s) == 5:
            guides[s[4]].append((cur, tuple(map(int, s[:4]))))
# gcell size: the most common guide box side
sides = collections.Counter()
for layer, lst in guides.items():
    for _, (x0, y0, x1, y1) in lst[:20000]:
        sides[min(x1 - x0, y1 - y0)] += 1
gc = sides.most_common(1)[0][0]
print(f"gcell {gc / DBU:.2f} um")

dem = {l: collections.Counter() for l in PITCH}
mod_dem = {l: collections.Counter() for l in PITCH}
cell_mods = {l: collections.defaultdict(collections.Counter) for l in PITCH}
for layer in PITCH:
    for net, (x0, y0, x1, y1) in guides.get(layer, []):
        gx0, gy0 = x0 // gc, y0 // gc
        gx1, gy1 = max(gx0 + 1, x1 // gc), max(gy0 + 1, y1 // gc)
        lab = net_label.get(net) or "?"
        for gx in range(gx0, gx1):
            for gy in range(gy0, gy1):
                dem[layer][gx, gy] += 1
                cell_mods[layer][gx, gy][lab] += 1
        mod_dem[layer][lab] += (gx1 - gx0) * (gy1 - gy0)

print("\n== routing demand (gcells crossed) by module, per layer ==")
tot = {l: sum(mod_dem[l].values()) or 1 for l in PITCH}
mods = collections.Counter()
for l in PITCH:
    mods.update(mod_dem[l])
print(f"{'module':40s} " + " ".join(f"{l:>14s}" for l in PITCH))
for m, _ in mods.most_common(18):
    print(f"{m:40s} " + " ".join(f"{mod_dem[l][m]:8d} {100 * mod_dem[l][m] / tot[l]:4.1f}%" for l in PITCH))

cap = {l: gc / DBU / PITCH[l] * 0.7 for l in PITCH}
for layer in ("Metal3", "Metal2"):
    hot = sorted(dem[layer].items(), key=lambda kv: -kv[1])
    n_over = sum(1 for _, d in hot if d > cap[layer])
    print(f"\n== {layer}: {n_over} gcells over derated capacity ({cap[layer]:.1f} tracks); top 12 ==")
    for (gx, gy), d in hot[:12]:
        top = ", ".join(f"{m} {c}" for m, c in cell_mods[layer][gx, gy].most_common(3))
        print(f"  ({gx * gc / DBU:7.1f},{gy * gc / DBU:6.1f}) {d:3d}/{cap[layer]:.0f}  {top}")
    # which modules own the demand inside over-capacity gcells
    c = collections.Counter()
    for k, d in hot:
        if d <= cap[layer]:
            break
        c.update(cell_mods[layer][k])
    s = sum(c.values()) or 1
    print(f"  modules in over-capacity {layer} gcells: " +
          ", ".join(f"{m} {100 * v / s:.0f}%" for m, v in c.most_common(8)))

# coarse heat map of Metal3 usage ratio (top row = top edge, where the pins are)
xs = [k[0] for k in dem["Metal3"]] + [0]
ys = [k[1] for k in dem["Metal3"]] + [0]
W, H = 86, 18
nx, ny = max(xs) + 1, max(ys) + 1
print("\n== Metal3 demand / capacity (0-9 = 0-90%+, # = over), die 1724 x 711 um ==")
for r in range(H - 1, -1, -1):
    row = ""
    for c in range(W):
        cells = [(gx, gy) for gx in range(c * nx // W, max(c * nx // W + 1, (c + 1) * nx // W))
                 for gy in range(r * ny // H, max(r * ny // H + 1, (r + 1) * ny // H))]
        v = sum(dem["Metal3"][k] for k in cells) / (len(cells) * cap["Metal3"])
        row += "#" if v > 1 else str(min(9, int(v * 10)))
    print(row)
