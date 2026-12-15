#!/usr/bin/env python3
"""Group the paths of a LibreLane STA max.rpt (text, up to 1000 paths) by start/end register.

usage: rpt_groups.py <max.rpt> <netlist.nl.v> [--top 12] [--oneline]

Flop instances in the flattened netlist are _NNNNN_; their Q nets keep the RTL names, so each
start/end instance is named after its Q net with bit indices removed. Per group: number of
paths, worst slack, worst stage slew. --oneline prints one line (for CI annotations).
"""
import re, sys, collections, argparse

ap = argparse.ArgumentParser()
ap.add_argument("rpt"); ap.add_argument("netlist")
ap.add_argument("--top", type=int, default=12)
ap.add_argument("--oneline", action="store_true")
a = ap.parse_args()

qnet = {}
inst_re = re.compile(r"^\s*(sg13cmos5l_\w+|RM_IHPSG13\w+)\s+(\S+)\s*\(")
cur = None; buf = ""
for line in open(a.netlist, errors="replace"):
    m = inst_re.match(line)
    if m:
        cur = m.group(2).lstrip("\\"); buf = ""
    if cur is not None:
        buf += line
        if ";" in line:
            pm = re.search(r"\.Q\s*\(\s*([^)]*?)\s*\)", buf)
            if pm:
                qnet[cur] = pm.group(1).lstrip("\\").strip()
            cur = None

def name(pin):
    if re.match(r"^(ui_in|uio_in|uio_out|uio_oe|uo_out|ena|rst_n|clk)\b", pin):
        return "port:" + re.sub(r"\[\d+\]", "", pin)
    inst = pin.rsplit("/", 1)[0]
    if "imem" in inst: return "IMEM"
    if "dmem" in inst: return "DMEM"
    n = qnet.get(inst, inst)
    n = re.sub(r"\[\d+\]", "", n)
    n = n.replace("u_top.", "").replace("u_periph.u_ports.g_port.u_port.", "port.")
    n = n.replace("u_core.u_rf.genblk1.g_flops.", "rf.").replace("u_core.u_rf.genblk1.g_latch.", "rf.")
    return n

paths = []
st = en = None; maxslew = 0.0
for line in open(a.rpt, errors="replace"):
    if line.startswith("Startpoint:"):
        st = line.split()[1]; maxslew = 0.0
    elif line.startswith("Endpoint:"):
        en = line.split()[1]
    elif "slack" in line and st:
        paths.append((float(line.split()[0]), name(st), name(en), en, maxslew)); st = None
    elif st and re.match(r"^\s+\d+\s+[\d.]+\s+([\d.]+)\s+[\d.]+\s+[\d.]+\s+[v^]", line):
        s = float(line.split()[2]); maxslew = max(maxslew, s)
seen = set(); uniq = []
for p in paths:
    if p[3] not in seen:
        seen.add(p[3]); uniq.append(p)
g = collections.defaultdict(list)
for p in uniq:
    if p[0] < 0:
        g[(p[1], p[2])].append(p)
rows = sorted(g.items(), key=lambda kv: min(x[0] for x in kv[1]))[: a.top]
if a.oneline:
    print(f"{len(uniq)} endpoints in rpt; " + "; ".join(
        f"{s}->{e} n={len(v)} ws={min(x[0] for x in v):.2f} slew={max(x[4] for x in v):.1f}"
        for (s, e), v in rows))
else:
    print(f"{len(uniq)} unique endpoints in {a.rpt} (report is capped at 1000 paths)")
    for (s, e), v in rows:
        print(f"{len(v):5d} {min(x[0] for x in v):8.3f}  maxslew {max(x[4] for x in v):5.2f}  {s} -> {e}")
