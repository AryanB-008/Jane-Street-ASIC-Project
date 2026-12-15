# Build the Pmod B pin finder (fpga/pinfind/mt_pinfind.v) for the Boolean board.
#   vivado -mode batch -source fpga/pinfind/build.tcl      -> fpga/out/pinfind/pinfind.bit
# Program it like the main design: vivado -mode batch -source fpga/program.tcl \
#   -tclargs fpga/out/pinfind/pinfind.bit       (owner steps: fpga/README.md, "Pin finder")
if {[info exists ::env(MT_VIVADO_THREADS)]} { set_param general.maxThreads $::env(MT_VIVADO_THREADS) }
set here [file dirname [file normalize [info script]]]
set out  [file join [file dirname $here] out pinfind]
file mkdir $out
cd $out
read_verilog [file join $here mt_pinfind.v]
read_xdc [file join $here pinfind.xdc]
synth_design -top mt_pinfind -part xc7s50csga324-1
opt_design
place_design
route_design
report_timing_summary -file [file join $out timing_summary.rpt]
report_utilization -file [file join $out utilization.rpt]
report_io -file [file join $out io.rpt]
report_drc -file [file join $out drc.rpt]
foreach p [get_ports] {
    if {[get_property PACKAGE_PIN $p] eq ""} { error "port $p has no PACKAGE_PIN" }
}
set wns [get_property SLACK [get_timing_paths -delay_type max -max_paths 1]]
set whs [get_property SLACK [get_timing_paths -delay_type min -max_paths 1]]
puts "Pin finder: setup WNS = $wns ns, hold WHS = $whs ns"
if {$wns < 0 || $whs < 0} { error "pin finder: timing not met" }
set bit [file join $out pinfind.bit]
write_bitstream -force $bit
puts "Bitstream: $bit"
