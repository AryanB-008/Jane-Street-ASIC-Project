#!/usr/bin/env bash
# Full local build of the "IR-drop report back on" proposal WITHOUT touching src/config.json:
#   - the SRAM LEF is the band-patched copy verif/irdrop/RM_IHPSG13_1P_1024x32_c2_bm_bist.noband.lef
#     (Metal4 OBS band rectangles removed; lef_band.py proved the GDS has no Metal4 there)
#   - RUN_IRDROP_REPORT true
# Everything else is src/config_merged.json as tt_tool made it for the last harden-local run.
#   verif/irdrop/variant.sh <run dir>      e.g. scripts/detach.sh irfix verif/irdrop/variant.sh runs/irfix
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
[ -f "$REPO/src/config_merged.json" ] || { echo "run scripts/harden-local.sh once first (makes src/config_merged.json)"; exit 1; }
python3 - "$REPO/src/config_merged.json" "$REPO/src/config_merged_irfix.json" <<'EOF'
import json, sys
c = json.load(open(sys.argv[1]))
c["MACROS"]["RM_IHPSG13_1P_1024x32_c2_bm_bist"]["lef"] = [
    "dir::../verif/irdrop/RM_IHPSG13_1P_1024x32_c2_bm_bist.noband.lef"]
c["RUN_IRDROP_REPORT"] = True
json.dump(c, open(sys.argv[2], "w"), indent=2)
EOF
rd="$(mkdir -p "$1" && cd "$1" && pwd)"
exec "$REPO/scripts/pe/lvs/flow.sh" "$rd" "$REPO/src/config_merged_irfix.json"
