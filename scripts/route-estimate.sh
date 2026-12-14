#!/usr/bin/env bash
# Local estimate of routing congestion for the Tiny Tapeout chip build: scripts/place-estimate.sh
# (synthesis -> placement -> CTS -> post-CTS timing repair), then the PDN and global routing with
# CI's settings, in ~15-25 min instead of a 6-hour CI run that times out in detailed routing.
#   scripts/route-estimate.sh <out_dir>
# Defaults are the CI config of commit bc69a42 (gds #4): SYNTH_STRATEGY "AREA 2", clock
# uncertainty 0.15, hold margin 0.05, density 60, routability-driven global placement.
# Extra knobs (environment, besides place-estimate.sh's):
#   PE_GPL_PAD=<sites>   GPL_CELL_PADDING (split left/right as LibreLane does)
#   PE_DPL_PAD=<sites>   DPL_CELL_PADDING
#   PE_ROUTABILITY=0     no routability-driven GPL (CI: PL_ROUTABILITY_DRIVEN 1)
#   PE_GRT_ADJ=0.3       GRT_ADJUSTMENT
#   PE_OBS_M4=1          Metal4 routing obstruction over the SRAM macros (ROUTING_OBSTRUCTIONS)
#   PE_DRT_ITERS=<n>     also run n detailed-routing iterations (slow: ~1.5 CPU-hours each)
# Output: <out_dir>/summary.txt (place-estimate's lines + GRT per-layer usage/overflow and
# wirelength), <out_dir>/route.guide, insts.txt (for scripts/pe/hotspots.py), grt.odb.
# Calibration (gds #4 netlist and config, CI vs this script): see docs/STATUS.md.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT=$(mkdir -p "${1:?usage: route-estimate.sh <out_dir>}" && cd "$1" && pwd)
export SYNTH_STRATEGY=${SYNTH_STRATEGY:-AREA_2} UNCERTAINTY=${UNCERTAINTY:-0.15} \
  HOLD_MARGIN=${HOLD_MARGIN:-0.05} PE_ROUTABILITY=${PE_ROUTABILITY:-1} PE_ROUTE=1
"$REPO/scripts/place-estimate.sh" "$OUT" > "$OUT/place-estimate.out" || { tail -30 "$OUT/place-estimate.out"; exit 1; }
python3 "$REPO/scripts/pe/grt_summary.py" "$OUT/openroad.log" >> "$OUT/summary.txt"
cat "$OUT/summary.txt"
