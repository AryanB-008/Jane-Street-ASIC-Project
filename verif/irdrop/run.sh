#!/usr/bin/env bash
# Separate static IR-drop analysis of a finished LibreLane run (OpenROAD PSM), see README.md.
#   verif/irdrop/run.sh <librelane run dir> [results dir]      (default: verif/irdrop/results)
# Env: JOBS (parallel PSM runs, default 8), CORNERS, ACTS, SOURCES (subsets of the defaults below).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
MAIN="$(cd "$REPO" && git rev-parse --path-format=absolute --git-common-dir | sed 's#/.git$##')"
T="$MAIN/tools"
RUN="$(cd "$1" && pwd)"; OUTD="${2:-$HERE/results}"
mkdir -p "$OUTD"
OUTD="$(cd "$OUTD" && pwd)"
P="$T/pdk/ihp-sg13cmos5l/libs.ref"
SRAM=RM_IHPSG13_1P_1024x32_c2_bm_bist
F="$RUN/final"
D=tt_um_metronome_protocol_emu

# 1. SRAM LEF with the Metal4 OBS band removed only where the GDS has no Metal4
"$T/klayout-env/bin/python" -I "$HERE/lef_band.py" "$P/sg13cmos5l_sram/lef/$SRAM.lef" \
  "$P/sg13cmos5l_sram/gds/$SRAM.gds" "$OUTD/$SRAM.irdrop.lef" "$OUTD/lef_band.txt" > /dev/null

export TECH_LEF="$P/sg13cmos5l_stdcell/lef/sg13cmos5l_tech.lef"
export CELL_LEF="$P/sg13cmos5l_stdcell/lef/sg13cmos5l_stdcell.lef"
export DEF="$F/def/$D.def" SDC="$F/sdc/$D.sdc" SPEF="$F/spef/nom/$D.nom.spef"

# corner: stdcell lib, SRAM lib, VDD, SRAM max energy per access (pJ, A_CLK rise_power
# "A_MEN & A_WEN & A_REN" in the SRAM lib) -> mW at the 60 MHz clock
declare -A STD=([typ]=typ_1p20V_25C [fast]=fast_1p32V_m40C [slow]=slow_1p08V_125C)
declare -A SRL=([typ]=typ_1p20V_25C [fast]=fast_1p32V_m55C [slow]=slow_1p08V_125C)
declare -A VDDS=([typ]=1.20 [fast]=1.32 [slow]=1.08)
declare -A EPJ=([typ]=61.8765 [fast]=76.2622 [slow]=49.3119)
CORNERS=${CORNERS:-"typ fast slow"}
# activity: "default" = OpenSTA default (inputs 0.1/cycle, propagated), SRAM power from the lib
#           "stress"  = every net toggles in 20% of cycles + both SRAMs accessed every cycle
ACTS=${ACTS:-"default stress"}
SOURCES=${SOURCES:-"EDGE2 EDGE_T EDGE_B STRAPS FULL"}

# 2. the stock LEF as a control: reproduces the flow's PSM-0069 (shorts with the OBS band)
jobs_file=$(mktemp)
echo "control" >> "$jobs_file"
for c in $CORNERS; do for a in $ACTS; do for s in $SOURCES; do echo "$c $a $s" >> "$jobs_file"; done; done; done

one() {
  set -euo pipefail
  if [ "$1" = control ]; then
    o="$OUTD/control_stock_lef"; mkdir -p "$o"
    SRAM_LEF="$P/sg13cmos5l_sram/lef/$SRAM.lef" LIBS="$P/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_typ_1p20V_25C.lib $P/sg13cmos5l_sram/lib/${SRAM}_typ_1p20V_25C.lib" \
      VDD=1.20 ACT= SRAM_MW= SOURCE=EDGE2 OUT="$o" CONTROL=1 \
      "$T/tt-venv/bin/openroad" -no_splash -exit "$HERE/irdrop.tcl" > "$o/psm.log" 2>&1 || true
    return
  fi
  c=$1 a=$2 s=$3
  o="$OUTD/${c}_${a}_${s}"; mkdir -p "$o"
  act=; mw=
  if [ "$a" = stress ]; then act=0.2; mw=$(python3 -c "print(${EPJ[$c]}e-12*60e6*1e3)"); fi
  SRAM_LEF="$OUTD/$SRAM.irdrop.lef" LIBS="$P/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_${STD[$c]}.lib $P/sg13cmos5l_sram/lib/${SRAM}_${SRL[$c]}.lib" \
    VDD=${VDDS[$c]} ACT=$act SRAM_MW=$mw SOURCE=$s OUT="$o" \
    "$T/tt-venv/bin/openroad" -no_splash -exit "$HERE/irdrop.tcl" > "$o/psm.log" 2>&1
}
export -f one
export OUTD P SRAM T HERE
export STD_S="$(declare -p STD SRL VDDS EPJ)"
# bash cannot export arrays: re-declare them in each job
xargs -P "${JOBS:-8}" -L 1 bash -c 'eval "$STD_S"; one "$@"' _ < "$jobs_file" || echo "run.sh: some PSM runs failed (see <result>/psm.log)"
rm -f "$jobs_file"

# 3. summary table, SRAM supply pins, IR maps
"$T/tt-venv/bin/python" -I "$HERE/summarize.py" "$OUTD" "$RUN"
