#!/usr/bin/env bash
# Pre-layout timing AFTER OpenROAD's resizer (buffering + gate sizing, no placement, no wires),
# which is what the real flow does before routing. Closer to reality than scripts/sta.sh on
# the raw synthesis netlist, still optimistic about wires.
#   scripts/sta-resized.sh [corner] [period_ns]      corner: slow (default) | typ
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$REPO/scripts/env.sh"
CORNER=${1:-slow}
PERIOD=${2:-16.667}
case $CORNER in
  typ)  C=typ_1p20V_25C;  S=typ_1p20V_25C ;;
  slow) C=slow_1p08V_125C; S=slow_1p08V_125C ;;
esac
[ -f "$REPO/synth/out/netlist_$CORNER.v" ] || "$REPO/scripts/synth-area.sh" "$CORNER" >/dev/null
L="$PDK_ROOT/$PDK/libs.ref"
T="$REPO/synth/out/resize_$CORNER.tcl"
cat > "$T" <<TCL
read_lef $L/sg13cmos5l_stdcell/lef/sg13cmos5l_tech.lef
read_lef $L/sg13cmos5l_stdcell/lef/sg13cmos5l_stdcell.lef
read_lef $L/sg13cmos5l_sram/lef/RM_IHPSG13_1P_1024x32_c2_bm_bist.lef
read_lef $L/sg13cmos5l_sram/lef/RM_IHPSG13_2P_64x32_c2.lef
read_liberty $L/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_$C.lib
read_liberty $L/sg13cmos5l_sram/lib/RM_IHPSG13_1P_1024x32_c2_bm_bist_$S.lib
read_liberty $L/sg13cmos5l_sram/lib/RM_IHPSG13_2P_64x32_c2_$S.lib
read_verilog $REPO/synth/out/netlist_$CORNER.v
link_design tt_um_metronome_protocol_emu
create_clock -name clk -period $PERIOD [get_ports clk]
set_clock_uncertainty 0.3 [get_clocks clk]
set_input_delay  [expr $PERIOD * 0.4] -clock clk [delete_from_list [all_inputs] [get_ports clk]]
set_output_delay [expr $PERIOD * 0.4] -clock clk [all_outputs]
set_load 0.05 [all_outputs]
puts "--- before resizing"
report_wns
repair_design
repair_timing -setup
puts "--- after resizing"
report_wns
report_tns
report_checks -path_delay max -digits 2
report_design_area
TCL
"$MT_TOOLS/eda/bin/openroad" -no_init -exit "$T" > "$REPO/synth/out/resize_$CORNER.rpt" 2>&1 || true
grep -E "^--- |^wns|^tns|Startpoint|Endpoint|slack \(|Design area" "$REPO/synth/out/resize_$CORNER.rpt"
