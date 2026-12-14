#!/usr/bin/env python3
"""Tabulate a scripts/pe/sweep.sh output directory (Markdown)."""
import glob, os, re, sys

out = sys.argv[1]


def syn_info(key):
    d = f"{out}/syn/{key}"
    s = open(f"{d}/summary.txt").read() if os.path.exists(f"{d}/summary.txt") else ""
    area = re.search(r"synth_stdcell_area=([\d.]+)", s)
    log = open(f"{d}/synth.log").read() if os.path.exists(f"{d}/synth.log") else ""
    flops = re.findall(r"^\s+(\d+)\s+\S+\s+sg13cmos5l_dfrbpq_1$", log, re.M)
    return (float(area.group(1)) if area else None), (int(flops[-1]) if flops else None)


rows = []
for f in sorted(glob.glob(f"{out}/run/*/summary.txt")):
    name = os.path.basename(os.path.dirname(f))
    s = open(f).read()
    key = open(f"{out}/run/{name}.syn").read().strip()
    sa, fl = syn_info(key)
    fin = re.search(r"^AREA final (.*)$", s, re.M)
    tim = dict(re.findall(r"(setup_\w+|hold_\w+)=(-?[\d.]+)", (re.search(r"^TIMING final.*$", s, re.M) or [""])[0]))
    cal = re.search(r"CALIBRATED movable=(\d+) util_rows=([\d.]+)% util_ci_dpl=([\d.]+)%", s)
    hold = re.search(r"hold=(\d+)/(\d+)", fin.group(1)) if fin else None
    raw = re.search(r"movable=(\d+)", fin.group(1)) if fin else None
    dpl = "ok" if "DPL ok" in s else ("FAIL" if "DPL failed" in s else "?")
    cfg = re.search(r"^config: .*?STRATEGY='([^']*)' PERIOD=(\S+) UNC=(\S+) HOLD_MARGIN=(\S+) DENSITY=(\S+) TIE_SINGLETON=(\S+)", s, re.M)
    cfg = list(cfg.groups()) if cfg else ["?"] * 6
    # synthesis knobs are recorded with the netlist (runs reuse it via NETLIST=)
    senv = open(f"{out}/syn/{key}/env").read() if os.path.exists(f"{out}/syn/{key}/env") else ""
    m = re.search(r"^SYNTH_STRATEGY=(\S+)", senv, re.M)
    cfg[0] = m.group(1).replace("_", " ") if m else "DELAY 4"
    rows.append((name, key, cfg, sa, fl,
                 int(raw.group(1)) if raw else None,
                 int(cal.group(1)) if cal else None, cal.group(3) if cal else "?",
                 hold.groups() if hold else ("0", "0"), tim, dpl,
                 (re.search(r"^GRT (.*)$", s, re.M) or [None, ""])[1]))

print("| run | synth | strategy | period | unc | hold margin | synth std-cell um^2 | flops | "
      "final movable (cal.) | util (CI DPL scale) | hold bufs um^2 / n | setup WNS typ | "
      "setup WNS slow | hold WNS fast | DPL | GRT (route-estimate) |")
print("|" + "---|" * 16)
for name, key, cfg, sa, fl, raw, cal, util, hold, tim, dpl, grt in rows:
    print(f"| {name} | {key} | {cfg[0]} | {cfg[1]} | {cfg[2]} | {cfg[3]} | "
          f"{sa:,.0f} | {fl} | {cal:,} | {util}% | {int(hold[0]):,} / {hold[1]} | "
          f"{tim.get('setup_typ', '?')} | {tim.get('setup_slow', '?')} | {tim.get('hold_fast', '?')} | {dpl} | {grt} |"
          if sa and cal else f"| {name} | {key} | (failed or incomplete) |")
