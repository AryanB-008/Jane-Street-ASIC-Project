#!/usr/bin/env bash
# WIP (unfinished): local estimate of the LibreLane placement area/utilization.
# Done so far: step 1 only, synthesis with LibreLane's OWN Yosys script (synthesize.py from
# tools/tt-venv, which has pyosys), driven by the config.json/extra.json of a CI run's
# 06-yosys-synthesis step with the paths rewritten to the local PDK and src/. Not yet run to
# completion locally. TODO: OpenROAD floorplan/macros/GPL/repair_design/CTS/repair_timing
# (setup+hold)/DPL and the area/utilization/WNS report.
#   scripts/place-estimate.sh <ci_run_dir> <out_dir> [src_dir]
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MAIN="${MT_MAIN:-/home/aryan/Downloads/jane-street-asic/protocol-emulator}"   # tools/ lives here
CI=${1:?CI run dir (runs/wokwi)}; OUT=${2:?output dir}; SRC=${3:-$REPO/src}
mkdir -p "$OUT"
CIPDK=/home/runner/.ciel/ciel/ihp-sg13/versions/e73adb4045731ddec21634146d536380057f6a26
CISRC=/home/runner/work/Jane-Street-ASIC-Project/Jane-Street-ASIC-Project/src
sed -e "s#$CIPDK#$MAIN/tools/pdk#g" -e "s#$CISRC#$SRC#g" "$CI/06-yosys-synthesis/config.json" > "$OUT/synth_config.json"
sed -e "s#$CIPDK#$MAIN/tools/pdk#g" "$CI/06-yosys-synthesis/extra.json" > "$OUT/synth_extra.json"
# Overrides for experiments, e.g. SYNTH_STRATEGY="AREA 0" CLOCK_PERIOD=20
python3 - "$OUT/synth_config.json" <<'PY'
import json, os, sys
c = json.load(open(sys.argv[1]))
for k in ("SYNTH_STRATEGY", "CLOCK_PERIOD"):
    if os.environ.get(k):
        c[k] = float(os.environ[k]) if k == "CLOCK_PERIOD" else os.environ[k]
json.dump(c, open(sys.argv[1], "w"), indent=1)
PY
PY_SYN="$MAIN/tools/tt-venv/lib/python3.14/site-packages/librelane/scripts/pyosys/synthesize.py"
PATH="$MAIN/tools/oss-cad-suite/bin:$PATH" "$MAIN/tools/tt-venv/bin/python" "$PY_SYN" \
  --config-in "$OUT/synth_config.json" --extra-in "$OUT/synth_extra.json" \
  --output "$OUT/netlist.nl.v" > "$OUT/synth.log" 2>&1
grep "Chip area" "$OUT/synth.log" | tail -1
echo "TODO: OpenROAD placement flow not written yet" >&2
