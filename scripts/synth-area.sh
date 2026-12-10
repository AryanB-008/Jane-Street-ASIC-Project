#!/usr/bin/env bash
# Synthesize Metronome to IHP SG13CMOS5L standard cells and report area (Plan 1, Task 8).
# SRAM macros are blackboxes (their area is added from the LEF sizes).
#   scripts/synth-area.sh [corner]     corner: typ (default) | slow | fast
# Prints cell area per module and the total against the 8x4-tile die. Netlist and full report
# go to synth/out/.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$REPO/scripts/env.sh"
CORNER=${1:-typ}
case $CORNER in
  typ)  LIB=sg13cmos5l_stdcell_typ_1p20V_25C.lib ;;
  slow) LIB=sg13cmos5l_stdcell_slow_1p08V_125C.lib ;;
  fast) LIB=sg13cmos5l_stdcell_fast_1p32V_m40C.lib ;;
esac
LIBP="$PDK_ROOT/$PDK/libs.ref/sg13cmos5l_stdcell/lib/$LIB"
OUT="$REPO/synth/out"; mkdir -p "$OUT"
SRCS=$(sed -n '/source_files:/,/^[^ ]/p' "$REPO/info.yaml" | grep -o '"[^"]*\.v"' | tr -d '"' \
       | sed "s#^#$REPO/src/#" | tr '\n' ' ')
CLK_PS=16667        # 60 MHz
# ADDER=ks (default) maps adders/comparators to Kogge-Stone (log-depth carry) instead of
# Yosys' default ripple carry; ADDER=ripple keeps the default.
ADDER=${ADDER:-ks}
ADDER_MAP=""
[ "$ADDER" = ks ] && ADDER_MAP="techmap -map +/techmap.v -map +/choices/kogge-stone.v"

yosys -q -l "$OUT/synth_$CORNER.log" -p "
  read_verilog -sv $SRCS
  hierarchy -check -top tt_um_metronome_protocol_emu
  synth -top tt_um_metronome_protocol_emu -run :fine
  ${ADDER_MAP}
  synth -top tt_um_metronome_protocol_emu -run fine:
  dfflibmap -liberty $LIBP
  abc -D $CLK_PS -liberty $LIBP
  opt_clean -purge
  tee -o $OUT/area_$CORNER.txt stat -liberty $LIBP
  flatten
  opt_clean -purge
  tee -o $OUT/area_flat_$CORNER.txt stat -liberty $LIBP
  write_verilog -noattr $OUT/netlist_$CORNER.v
"
# SRAM area from the LEF sizes of the macros actually in the netlist
N1P=$(grep -c "RM_IHPSG13_1P_1024x32_c2_bm_bist " "$OUT/netlist_$CORNER.v" || true)
N2P=$(grep -c "RM_IHPSG13_2P_64x32_c2 " "$OUT/netlist_$CORNER.v" || true)
SRAM_UM2=$(python3 -c "print($N1P * 416.64 * 336.46 + $N2P * 702.83 * 74.87)")
SRAM_DESC="${N1P} x 1P_1024x32 + ${N2P} x 2P_64x32"
python3 - "$OUT/area_$CORNER.txt" "$OUT/area_flat_$CORNER.txt" "$SRAM_UM2" "$SRAM_DESC" <<'PY'
import re, sys
per, flat, sram = open(sys.argv[1]).read(), open(sys.argv[2]).read(), float(sys.argv[3])
die = 1724 * 710   # 8x4 tiles, approx. um^2 (see design doc)
print("Cell area by module (um^2, own cells only):")
for m, a in re.findall(r"=== (\S+) ===.*?Chip area for module '\S+': ([\d.]+)", per, re.S):
    m = re.sub(r"^\$paramod\S*?\\", "", m).split("\\")[0]
    print(f"  {m:14s} {float(a):10.0f}  ({100*float(a)/die:4.1f}% of die)")
total = float(re.findall(r"Chip area for (?:top )?module '\S+': ([\d.]+)", flat)[-1])
cells = (re.findall(r"Number of cells:\s+(\d+)", flat) or re.findall(r"^\s+(\d+)\s+\S+\s+cells$", flat, re.M))[-1]
print(f"Logic total: {total:.0f} um^2 in {cells} cells = {100*total/die:.1f}% of die")
print(f"SRAM ({sys.argv[4]}): {sram:.0f} um^2 = {100*sram/die:.1f}% of die")
print(f"Logic + SRAM: {100*(total+sram)/die:.1f}% of die (placement density limits usable area to ~60-70%)")
PY
