#!/usr/bin/env bash
# Pre-layout static timing of the synthesized netlist with OpenSTA (Plan 1, Task 8).
#   scripts/sta.sh [corner] [period_ns]     corner: slow (default) | typ | fast; period 16.667
# Runs scripts/synth-area.sh first if the netlist is missing. No wire parasitics: real paths
# after place-and-route will be slower, so keep a margin (aim for >= 25% slack here).
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$REPO/scripts/env.sh"
CORNER=${1:-slow}
PERIOD=${2:-16.667}
STA="$MT_TOOLS/eda/bin/sta"
case $CORNER in
  typ)  C=typ_1p20V_25C;  S=typ_1p20V_25C ;;
  slow) C=slow_1p08V_125C; S=slow_1p08V_125C ;;
  fast) C=fast_1p32V_m40C; S=fast_1p32V_m55C ;;
esac
[ -f "$REPO/synth/out/netlist_$CORNER.v" ] || "$REPO/scripts/synth-area.sh" "$CORNER" >/dev/null
L="$PDK_ROOT/$PDK/libs.ref"
cat > "$REPO/synth/out/sta_$CORNER.tcl" <<TCL
read_liberty $L/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_$C.lib
read_liberty $L/sg13cmos5l_sram/lib/RM_IHPSG13_1P_1024x32_c2_bm_bist_$S.lib
read_liberty $L/sg13cmos5l_sram/lib/RM_IHPSG13_2P_64x32_c2_$S.lib
read_verilog $REPO/synth/out/netlist_$CORNER.v
link_design tt_um_metronome_protocol_emu
create_clock -name clk -period $PERIOD [get_ports clk]
set_clock_uncertainty 0.3 [get_clocks clk]
# pads: inputs arrive 40% into the cycle, outputs must leave 40% before its end
set_input_delay  [expr $PERIOD * 0.4] -clock clk [delete_from_list [all_inputs] [get_ports clk]]
set_output_delay [expr $PERIOD * 0.4] -clock clk [all_outputs]
set_load 0.05 [all_outputs]
report_checks -path_delay max -group_count 3 -fields {slew cap} -digits 2
report_wns
report_tns
report_worst_slack -max
report_worst_slack -min
TCL
"$STA" -no_init -exit "$REPO/synth/out/sta_$CORNER.tcl" | tee "$REPO/synth/out/sta_$CORNER.rpt" \
  | grep -E "^(wns|tns|worst slack)|slack \(" | head -12
