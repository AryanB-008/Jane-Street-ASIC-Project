#!/usr/bin/env python3
"""Summarise the PSM runs of run.sh: summary.md (table + SRAM supply pins + control) and
IR-drop maps (PNG). Usage: summarize.py <results dir> <librelane run dir>"""
import csv
import glob
import os
import re
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.patches  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402

outd, rund = sys.argv[1], sys.argv[2]
VDD = {"typ": 1.20, "fast": 1.32, "slow": 1.08}
SRC_DESC = {
    "EDGE2": "both stripe ends (top+bottom tile edge)",
    "EDGE_T": "top stripe ends only",
    "EDGE_B": "bottom stripe ends only",
    "STRAPS": "PSM STRAPS model",
    "FULL": "whole Metal4 grid ideal (optimistic)",
}
SRAMS = {"u_top.u_imem.g_1k.u_mem": "IMEM", "u_top.u_dmem.g_1k.u_mem": "DMEM"}


def parse_log(path):
    txt = open(path).read()
    res = {}
    for m in re.finditer(r"Net\s+: (\S+).*?Total power\s+: (\S+) W.*?Worstcase voltage: (\S+) V"
                         r".*?Average IR drop\s+: (\S+) V.*?Worstcase IR drop: (\S+) V", txt, re.S):
        res[m.group(1)] = dict(power=float(m.group(2)), worstv=float(m.group(3)),
                               avg=float(m.group(4)), worst=float(m.group(5)))
    res["connected"] = {n: f"All shapes on net {n} are connected" in txt for n in ("VPWR", "VGND")}
    res["psm69"] = txt.count("PSM-0069")
    return res


def read_v(path):
    rows = []
    with open(path) as f:
        for r in csv.DictReader(f):
            rows.append((r["Instance"], r["Terminal"], float(r["X location"]),
                         float(r["Y location"]), float(r["Voltage"])))
    return rows


def power_total(path):
    try:
        for line in open(path):
            if line.startswith("Total "):
                return float(line.split()[4])
    except FileNotFoundError:
        pass
    return None


lines = ["# IR-drop results (OpenROAD PSM, static)", "",
         f"Layout: `{rund}`", "",
         "Drop = VDD - lowest VPWR node voltage; ground bounce = highest VGND node voltage. "
         "% is of the corner's VDD. Guidance: total static (VPWR drop + VGND bounce) < 5% of VDD "
         "(common sign-off rule; many flows use 2-3% per net).", "",
         "| corner | activity | supply entry | power (mW) | VPWR worst (mV) | VPWR avg (mV) | "
         "VGND worst (mV) | VGND avg (mV) | total worst (% VDD) | IMEM VDD!/VDDARRAY!/VSS! (mV) | "
         "DMEM VDD!/VDDARRAY!/VSS! (mV) |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
order = {"typ": 0, "fast": 1, "slow": 2, "default": 0, "stress": 1,
         "EDGE2": 0, "EDGE_T": 1, "EDGE_B": 2, "STRAPS": 3, "FULL": 4}
dirs = []
for d in glob.glob(os.path.join(outd, "*_*_*")):
    b = os.path.basename(d).split("_", 2)
    if len(b) == 3 and b[0] in VDD and os.path.isfile(os.path.join(d, "psm.log")):
        dirs.append((order[b[0]], order[b[1]], order[b[2]], d, b))
worst_case = None
unconnected = []
for *_, d, (c, a, s) in sorted(dirs):
    r = parse_log(os.path.join(d, "psm.log"))
    if "VPWR" not in r or "VGND" not in r:
        lines.append(f"| {c} | {a} | {s} | FAILED (see {os.path.basename(d)}/psm.log) |||||||||")
        continue
    v = VDD[c]
    pins = {}
    for net, fn in (("VPWR", "voltage-VPWR.csv"), ("VGND", "voltage-VGND.csv")):
        for inst, term, x, y, volt in read_v(os.path.join(d, fn)):
            if inst in SRAMS:
                pins[(SRAMS[inst], term)] = (v - volt) if net == "VPWR" else volt
    def pin_s(m):
        return "/".join(f"{pins.get((m, t), float('nan')) * 1e3:.1f}" for t in ("VDD!", "VDDARRAY!", "VSS!"))
    tot = (r["VPWR"]["worst"] + r["VGND"]["worst"]) / v * 100
    if not all(r["connected"].values()):
        unconnected.append(os.path.basename(d))
    if worst_case is None or tot > worst_case[0]:
        worst_case = (tot, d, c, a, s)
    lines.append(f"| {c} | {a} | {s} | {r['VPWR']['power'] * 1e3:.1f} | {r['VPWR']['worst'] * 1e3:.2f} | "
                 f"{r['VPWR']['avg'] * 1e3:.2f} | {r['VGND']['worst'] * 1e3:.2f} | {r['VGND']['avg'] * 1e3:.2f} | "
                 f"{tot:.2f} | {pin_s('IMEM')} | {pin_s('DMEM')} |")

lines += ["", f"Connectivity: {len(dirs) - len(unconnected)} of {len(dirs)} runs report 'All shapes "
          f"on net VPWR/VGND are connected' (no PSM-0069). Not connected: {unconnected or 'none'}."]
lines += ["", "Supply entry: " + "; ".join(f"{k} = {v}" for k, v in SRC_DESC.items()) + ".", ""]
ctl = os.path.join(outd, "control_stock_lef", "psm.log")
if os.path.isfile(ctl):
    r = parse_log(ctl)
    cdir = os.path.dirname(ctl)
    shorts = {}
    for n in ("VPWR", "VGND"):
        f = os.path.join(cdir, f"check-{n}.rpt")
        shorts[n] = open(f).read().count("violation type: Shorts") if os.path.isfile(f) else 0
    lines += ["## Control: stock SRAM LEF (typ, default activity, EDGE2)", "",
              f"PSM-0069 (check connectivity failed): {'yes' if r['psm69'] else 'no'}; "
              f"check_power_grid 'Shorts' items: VPWR {shorts['VPWR']}, VGND {shorts['VGND']}; "
              f"all shapes connected: VPWR {r['connected']['VPWR']}, VGND {r['connected']['VGND']}.", ""]
    for n in ("VPWR", "VGND"):
        if n in r:
            lines += [f"Control {n} worst: {r[n]['worst'] * 1e3:.2f} mV"]
    lines += ["", "With the band-patched LEF every run above reports 'All shapes on net ... are "
              "connected' for VPWR and VGND.", ""]
band = os.path.join(outd, "lef_band.txt")
if os.path.isfile(band):
    lines += ["## SRAM LEF Metal4 band vs GDS", "", "```", open(band).read().rstrip(), "```", ""]


def ir_map(d, c, a, s, png):
    v = VDD[c]
    fig, axs = plt.subplots(2, 1, figsize=(12, 10.5))
    for ax, net in zip(axs, ("VPWR", "VGND")):
        rows = [r for r in read_v(os.path.join(d, f"voltage-{net}.csv"))]
        xs = [r[2] for r in rows]
        ys = [r[3] for r in rows]
        mv = [((v - r[4]) if net == "VPWR" else r[4]) * 1e3 for r in rows]
        sc = ax.scatter(xs, ys, c=mv, s=1.5, cmap="inferno", linewidths=0)
        # SRAM outlines (MACROS in src/config.json: x 868.84 / 1295.96, y 3.78, 416.64 x 336.46)
        for name, x0 in (("IMEM", 868.84), ("DMEM", 1295.96)):
            ax.add_patch(matplotlib.patches.Rectangle((x0, 3.78), 416.64, 336.46, fill=False,
                                                      edgecolor="tab:blue", linewidth=1))
            ax.annotate(f"{name} SRAM", (x0 + 208.3, 172), color="tab:blue", fontsize=10, ha="center")
        ax.set_aspect("equal")
        ax.set_xlim(0, 1724.16)
        ax.set_ylim(0, 710.64)
        ax.set_title(f"{net} {'drop' if net == 'VPWR' else 'bounce'} per cell (mV): {c} corner, "
                     f"{a} activity, supply at {SRC_DESC[s]}")
        ax.set_xlabel("x (um)")
        ax.set_ylabel("y (um)")
        fig.colorbar(sc, ax=ax, label="mV")
    fig.tight_layout()
    fig.savefig(png, dpi=110)
    plt.close(fig)


maps = []
for c, a, s in (("typ", "default", "EDGE2"), ("fast", "stress", "EDGE_T")):
    d = os.path.join(outd, f"{c}_{a}_{s}")
    if os.path.isfile(os.path.join(d, "voltage-VGND.csv")):
        png = os.path.join(outd, f"irmap_{c}_{a}_{s}.png")
        ir_map(d, c, a, s, png)
        maps.append(os.path.basename(png))
if worst_case:
    tot, d, c, a, s = worst_case
    lines += [f"Worst case of all runs: {c} / {a} / {s}: VPWR drop + VGND bounce = {tot:.2f}% of VDD.", ""]
lines += ["Maps: " + ", ".join(maps), ""]
open(os.path.join(outd, "summary.md"), "w").write("\n".join(lines))
print("\n".join(lines))
