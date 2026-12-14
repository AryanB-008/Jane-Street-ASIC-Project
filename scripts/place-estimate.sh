#!/usr/bin/env bash
# Local estimate of what the Tiny Tapeout / LibreLane chip build does to area and timing, from
# synthesis to post-CTS timing repair (where gds #3 failed at 90.9% utilization), in ~10-20 min
# instead of a 40-minute CI run.
#   scripts/place-estimate.sh <out_dir>
# 1. Synthesis: LibreLane 3.1's own synthesize.py (tools/tt-venv has pyosys) with the gds #3
#    step-06 config (scripts/pe/synth_config.json): same Yosys passes, same ABC strategy.
# 2. Floorplan: scripts/pe/gen_fp.py writes the die, rows cut around the SRAM macros (10 um halo),
#    tracks and I/O pins as in gds #3.
# 3. OpenROAD (scripts/pe/flow.tcl, the 2024 build in tools/eda): global placement, repair_design
#    + tie fanout, CTS, repair_timing -setup and -hold, detailed placement, with base.sdc
#    constraints and fast/slow/typ corners as in CI.
# Output: <out_dir>/summary.txt (one line per stage: movable area by category, utilization
# against the row area, setup/hold WNS per corner).
#
# Knobs (environment):
#   SRC=<dir>               Verilog sources (default: src/); file list from info.yaml
#   SYNTH_STRATEGY="AREA 0" ABC strategy (CI: "DELAY 4")
#   CLOCK_PERIOD=20         ns (CI: 16.667)
#   HOLD_MARGIN=0.05        repair_timing -hold margin (CI: PL_RESIZER_HOLD_SLACK_MARGIN 0.1)
#   UNCERTAINTY=0.1         clock uncertainty (CI: CLOCK_UNCERTAINTY_CONSTRAINT 0.25)
#   DENSITY=70              global placement target density % (CI: 60)
#   TIE_SINGLETON=1         one tie-hi/tie-lo cell per design (hilomap -singleton) and no
#                           repair_tie_fanout (CI: one tie cell per tied pin)
#   MACROS="inst:cell:x:y:orient ..."  SRAM placement (default: IMEM, DMEM as in config.json;
#                           RFSRAM = also the two 2P_64x32 register-file macros)
#   CLOCKGATE=<n>           SYNTH_CLOCKGATE_MIN_WIDTH n with sg13cmos5l_lgcp_1 (automatic clock gating)
#   NETLIST=<file>          skip synthesis, use this netlist
#   THREADS=2               OpenROAD threads
#   SYNTH_ONLY=1            stop after synthesis
#   FROM_CTS=<out>/cts.odb  rerun only the timing repair from a saved post-CTS database
#                           (with NETLIST=<out>/netlist.nl.v); for HOLD_MARGIN/UNCERTAINTY sweeps
# Utilization is movable std-cell area / row area (= GPL "Utilization"; gds #3's DPL-0009 90.9%
# is 89.8% by this measure).
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MAIN="${MT_MAIN:-$(cd "$REPO" && git rev-parse --path-format=absolute --git-common-dir | sed 's#/.git$##')}"
TOOLS="$MAIN/tools"
OUT=$(mkdir -p "${1:?usage: place-estimate.sh <out_dir>}" && cd "$1" && pwd)
SRC=$(cd "${SRC:-$REPO/src}" && pwd)
PDKREF="$TOOLS/pdk/ihp-sg13cmos5l/libs.ref"
PE="$REPO/scripts/pe"
DEFAULT_MACROS="u_top.u_imem.g_1k.u_mem:RM_IHPSG13_1P_1024x32_c2_bm_bist:3.36:3.78:FS \
u_top.u_dmem.g_1k.u_mem:RM_IHPSG13_1P_1024x32_c2_bm_bist:430.48:3.78:FS"
MACROS=${MACROS:-$DEFAULT_MACROS}
# MACROS=RFSRAM: IMEM, DMEM and the two 2P_64x32 register-file macros (mt_regfile USE_SRAM=1)
# where config.json had them before commit 31faf81
# MACROS=MRIGHT: IMEM and DMEM at the bottom-right corner instead (logic near the top-left pins)
[ "$MACROS" = MRIGHT ] && MACROS="u_top.u_imem.g_1k.u_mem:RM_IHPSG13_1P_1024x32_c2_bm_bist:868.84:3.78:FS \
u_top.u_dmem.g_1k.u_mem:RM_IHPSG13_1P_1024x32_c2_bm_bist:1295.96:3.78:FS"
# MACROS=MMID: IMEM and DMEM side by side in the middle of the bottom edge
[ "$MACROS" = MMID ] && MACROS="u_top.u_imem.g_1k.u_mem:RM_IHPSG13_1P_1024x32_c2_bm_bist:644.04:3.78:FS \
u_top.u_dmem.g_1k.u_mem:RM_IHPSG13_1P_1024x32_c2_bm_bist:1071.16:3.78:FS"
[ "$MACROS" = RFSRAM ] && MACROS="$DEFAULT_MACROS \
u_top.u_core.u_rf.g_sram.u_rf1:RM_IHPSG13_2P_64x32_c2:857.60:3.78:FS \
u_top.u_core.u_rf.g_sram.u_rf2:RM_IHPSG13_2P_64x32_c2:857.60:631.26:N"
MACRO_CELLS=$(for m in $MACROS; do echo "$m" | cut -d: -f2; done | sort -u | tr '\n' ' ')
STRATEGY=$(echo "${SYNTH_STRATEGY:-DELAY 4}" | tr _ " ")   # AREA_0 = "AREA 0"
PERIOD=${CLOCK_PERIOD:-16.667}

if [ -z "${NETLIST:-}" ]; then
  FILES=$(sed -n '/source_files:/,/^[^ ]/p' "$REPO/info.yaml" | grep -o '"[^"]*\.v"' | tr -d '"')
  mkdir -p "$OUT/pyosys"
  cp "$TOOLS"/tt-venv/lib/python3.14/site-packages/librelane/scripts/pyosys/*.py "$OUT/pyosys/"
  if [ "${TIE_SINGLETON:-0}" = 1 ]; then
    sed -i 's/"hilomap",$/"hilomap", "-singleton",/' "$OUT/pyosys/synthesize.py"
    grep -q '"hilomap", "-singleton"' "$OUT/pyosys/synthesize.py"
  fi
  python3 - "$PE" "$OUT" "$TOOLS/pdk" "$SRC" "$STRATEGY" "$PERIOD" "$MACRO_CELLS" $FILES <<'PY'
import json, sys
pe, out, pdk, src, strategy, period, cells, files = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5], float(sys.argv[6]), sys.argv[7].split(), sys.argv[8:]
c = json.loads(open(f"{pe}/synth_config.json").read().replace("@PDK_ROOT@", pdk))
c["VERILOG_FILES"] = [f"{src}/{f}" for f in files]
c["DESIGN_DIR"] = src
c["SYNTH_STRATEGY"] = strategy
c["CLOCK_PERIOD"] = period
import os
if os.environ.get("CLOCKGATE"):   # SYNTH_CLOCKGATE_MIN_WIDTH with the PDK ICG
    c["SYNTH_CLOCKGATE_MIN_WIDTH"] = int(os.environ["CLOCKGATE"])
    c["SYNTH_CLOCKGATE_POSEDGE_ICG"] = "sg13cmos5l_lgcp_1/GATE/CLK/GCLK"
json.dump(c, open(f"{out}/synth_config.json", "w"), indent=1)
e = json.loads(open(f"{pe}/synth_extra.json").read().replace("@PDK_ROOT@", pdk))
sram = f"{pdk}/ihp-sg13cmos5l/libs.ref/sg13cmos5l_sram/lib"
for cell in cells:
    lib = f"{sram}/{cell}_typ_1p20V_25C.lib"
    for k in ("blackbox_models", "all_libs"):
        if lib not in e[k]:
            e[k].append(lib)
json.dump(e, open(f"{out}/synth_extra.json", "w"), indent=1)
PY
  ( cd "$OUT" && PATH="$TOOLS/oss-cad-suite/bin:$PATH" "$TOOLS/tt-venv/bin/python" pyosys/synthesize.py \
      --config-in synth_config.json --extra-in synth_extra.json --output "$OUT/netlist.nl.v" \
      > synth.log 2>&1 ) || { tail -20 "$OUT/synth.log"; exit 1; }
  NETLIST="$OUT/netlist.nl.v"
fi
SYN_AREA=$(grep -o "Chip area for module '[^']*': [0-9.]*" "$OUT/synth.log" 2>/dev/null | tail -1 | awk '{print $NF}' || true)

if [ "${SYNTH_ONLY:-0}" = 1 ]; then echo "synth_stdcell_area=${SYN_AREA:-?}" | tee "$OUT/summary.txt"; exit 0; fi
ROWAREA=$(python3 "$PE/gen_fp.py" "$PE/ci_pins.def" "$PDKREF/sg13cmos5l_sram/lef" "$OUT/fp.def" $MACROS)

PE_PDKREF=$PDKREF PE_OUT=$OUT PE_PERIOD=$PERIOD PE_UNCERTAINTY=${UNCERTAINTY:-0.25} \
PE_HOLD_MARGIN=${HOLD_MARGIN:-0.1} PE_DENSITY=${DENSITY:-60} \
PE_TIE_FANOUT=$([ "${TIE_SINGLETON:-0}" = 1 ] && echo 0 || echo 1) PE_ROW_AREA=$ROWAREA \
PE_MACRO_CELLS="$MACRO_CELLS" PE_FROM_CTS=${FROM_CTS:-} PE_NETLIST=$NETLIST PE_FPDEF=$OUT/fp.def PE_THREADS=${THREADS:-2} \
  "$TOOLS/eda/bin/openroad" -no_init -no_splash -exit "$PE/flow.tcl" > "$OUT/openroad.log" 2>&1 \
  || { tail -30 "$OUT/openroad.log"; exit 1; }
{
  echo "config: SRC=$SRC STRATEGY='$STRATEGY' PERIOD=$PERIOD UNC=${UNCERTAINTY:-0.25} HOLD_MARGIN=${HOLD_MARGIN:-0.1} DENSITY=${DENSITY:-60} TIE_SINGLETON=${TIE_SINGLETON:-0} MACROS='$MACROS'"
  echo "synth_stdcell_area=${SYN_AREA:-?} row_area=$ROWAREA"
  grep "^PE: " "$OUT/openroad.log" | sed 's/^PE: //'
  python3 - "$OUT/openroad.log" "$ROWAREA" ${FROM_CTS:+"$(dirname "$FROM_CTS")/openroad.log"} <<'PY'
# Calibration against gds #3 (same netlist through CI and through this script):
#   movable um^2      after GPL   repair_design   CTS       post-CTS repair (hold)
#   CI (LibreLane)    679,393     699,780         723,944   818,273  (DPL-0009 90.9%)
#   local (2024 OR)   679,393     756,099         762,964   858,971
# The 2024 resizer upsizes far more in repair_design, the 2024 CTS inserts fewer buffers,
# hold repair agrees within 2%. "cal" scales each local stage delta by CI/local.
import re, sys
log, rows = open(sys.argv[1]).read(), float(sys.argv[2])
if len(sys.argv) > 3:   # FROM_CTS: the earlier stages are in the original run's log
    log = open(sys.argv[3]).read() + log
a = dict(re.findall(r"^PE: AREA (\w+) movable=(\d+)", log, re.M))
if all(k in a for k in ("gpl", "repair_design", "cts", "final")):
    g, r, c, f = (float(a[k]) for k in ("gpl", "repair_design", "cts", "final"))
    cal = g + (r - g) * 20386.6 / 76706 + (c - r) * 24164.2 / 6865 + (f - c) * 94328.8 / 96007
    dpl = 100 * cal / (rows * 900190 / 911046.5)   # gds #3: 818,273 um^2 = 90.9% (DPL-0009)
    print(f"CALIBRATED movable={cal:.0f} util_rows={100*cal/rows:.1f}% util_ci_dpl={dpl:.1f}%"
          f" (raw local final {f:.0f} = {100*f/rows:.1f}%)")
PY
} | tee "$OUT/summary.txt"
