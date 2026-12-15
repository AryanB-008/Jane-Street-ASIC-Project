#!/usr/bin/env python3
"""Final annotations for one explore variant: flow result, routing, timing, sign-off counts.
Reads explore_state.json (monitor.py) and runs/wokwi/final/metrics.json."""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(__file__))
from monitor import RUN, drt_str, grt_str, state_now  # noqa: E402

V = os.environ.get("VARIANT", "local")
st = {}
if os.path.exists("explore_state.json"):
    st = json.load(open("explore_state.json"))
else:
    import time
    st = state_now(RUN, time.time())

parts = [f"FINAL rc={st.get('rc')} abort={st.get('abort')} runtime={st.get('elapsed_min')}min "
         f"last_step={st.get('step')}"]
if st.get("grt"):
    parts.append(grt_str(st["grt"]))
if st.get("drt"):
    parts.append(drt_str(st["drt"]))

import glob  # noqa: E402
met = {}
if os.path.exists(f"{RUN}/final/metrics.json"):
    met = json.load(open(f"{RUN}/final/metrics.json"))
else:  # flow stopped: cumulative metrics of the last finished step
    outs = sorted(glob.glob(f"{RUN}/[0-9]*-*/state_out.json"),
                  key=lambda p: int(os.path.basename(os.path.dirname(p)).split("-")[0]))
    if outs:
        try:
            met = json.load(open(outs[-1])).get("metrics", {})
        except Exception:
            met = {}
# which post-route STA corners are worst (the per-corner keys are added below)
lvs_keys = [k for k in met if "lvs" in k]
keys = ["route__drc_errors", "timing__setup__ws", "timing__hold__ws", "timing__setup_vio__count",
        "timing__hold_vio__count", "design__lvs_error__count", "magic__drc_error__count",
        "klayout__drc_error__count", "antenna__violating__nets", "route__wirelength",
        "design__instance__utilization", "design__max_slew_violation__count",
        "design__max_cap_violation__count"] + [k for k in lvs_keys if k != "design__lvs_error__count"]
m = []
for k in keys:
    if k in met:
        m.append(f"{k}={met[k]}")
for k, val in met.items():
    if k.startswith("timing__setup__ws__corner:") or k.startswith("timing__hold__ws__corner:"):
        m.append(f"{k.split('__')[2]}:{k.split(':', 1)[1]}={val:.3f}" if isinstance(val, (int, float)) else f"{k}={val}")
if m:
    parts.append("metrics: " + " ".join(m))

# post-route setup paths grouped by start/end register (scripts/pe/timing/rpt_groups.py)
import subprocess  # noqa: E402
nl = glob.glob(f"{RUN}/final/nl/*.nl.v")
for rpt in sorted(glob.glob(f"{RUN}/*-openroad-stapostpnr/nom_*/max.rpt")):
    corner = os.path.basename(os.path.dirname(rpt))
    if nl and ("slow" in corner or "typ" in corner):
        try:
            out = subprocess.run([sys.executable, "scripts/pe/timing/rpt_groups.py", rpt, nl[0],
                                  "--oneline", "--top", "10"], capture_output=True, text=True,
                                 timeout=600).stdout.strip()
            print(f"::notice title={V} paths {corner}::{out[:3000]}")
        except Exception as e:  # never fail the summary
            print(f"::warning title={V} paths {corner}::{e}")

# LVS details (netgen report): summary lines and the first mismatches
lvs_lines = []
for rpt in sorted(glob.glob(f"{RUN}/*-netgen-lvs/reports/lvs.netgen.rpt")):
    txt = open(rpt, errors="replace").read().splitlines()
    keep = [l.strip() for l in txt if re.search(
        r"do not match|match uniquely|Number of (devices|nets)|pin lists|Mismatch|disconnected|"
        r"no matching|Top level cell failed|Property errors|Subcircuit|Cell .* and", l)]
    lvs_lines += keep[:12] + ["..."] + keep[-12:]
    # first net/instance mismatch block of the top cell
    for i, l in enumerate(txt):
        if "Net:" in l or "Instance:" in l:
            lvs_lines += ["FIRST:"] + [x.strip() for x in txt[i:i + 14]]
            break
if lvs_lines:
    print(f"::warning title={V} LVS::" + " | ".join(re.sub(r"\s+", " ", x) for x in lvs_lines)[:6000])

# flow errors
errs = []
if os.path.exists("harden.log"):
    txt = open("harden.log", errors="replace").read()
    for line in txt.splitlines():
        if re.search(r"\bERROR\b|\[ERROR|Error:", line):
            errs.append(re.sub(r"\s+", " ", line.strip())[:200])
# power-grid check details (IRDropReport / PSM), so a PSM-0069 failure can be located
import glob  # noqa: E402
psm = {}
for lf in sorted(glob.glob(f"{RUN}/*-openroad-irdropreport/*.log")):
    for line in open(lf, errors="replace"):
        m = re.search(r"(PSM-\d+)\]?\s*(.*)", line)
        if m:
            key = m.group(1) + " " + re.sub(r"[\d.]+", "#", m.group(2))[:90]
            if key not in psm:
                psm[key] = [0, line.strip()[:220]]
            psm[key][0] += 1
if psm:
    print(f"::warning title={V} PSM::" + " || ".join(f"{n}x {ex}" for n, ex in list(psm.values())[:8]))
msg = " | ".join(parts)
print(f"::notice title={V} FINAL::{msg}")
b = st.get("drc_bins")
if b:
    print(f"::notice title={V} DRC-where::n={b['n']} {b['top']} srcs={b['srcs']} heat8x4(top row first)={b['heat']}")
if errs:
    print(f"::error title={V} flow errors::" + " || ".join(errs[-6:]))
with open(os.environ.get("GITHUB_STEP_SUMMARY", "/dev/null"), "a") as f:
    f.write(f"## {V}\n\n```\n{msg}\n{json.dumps(b) if b else ''}\n" + "\n".join(errs[-10:]) + "\n```\n")
