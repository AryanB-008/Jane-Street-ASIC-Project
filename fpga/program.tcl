# Program the Boolean Board over its USB-JTAG (volatile: lost at power-off).
#   vivado -mode batch -source fpga/program.tcl                       # fpga/out/build_60/...
#   vivado -mode batch -source fpga/program.tcl -tclargs 50           # the 50 MHz build
#   vivado -mode batch -source fpga/program.tcl -tclargs path/to/x.bit
set fpga [file dirname [file normalize [info script]]]
set arg 60
if {$argc > 0} { set arg [lindex $argv 0] }
if {[string match *.bit $arg]} {
    set bit [file normalize $arg]
} else {
    set bit [file join $fpga out build_${arg} metronome_${arg}mhz.bit]
}
if {![file exists $bit]} { error "no bitstream at $bit (run fpga/build.tcl first)" }

open_hw_manager
connect_hw_server
open_hw_target
set dev [lindex [get_hw_devices xc7s50*] 0]
if {$dev eq ""} { error "no XC7S50 found on the JTAG chain (board powered and plugged in?)" }
current_hw_device $dev
set_property PROGRAM.FILE $bit $dev
program_hw_devices $dev
puts "Programmed $dev with $bit"
close_hw_target
disconnect_hw_server
close_hw_manager
