# Vivado non-project build of Metronome for the Boolean Board (XC7S50-1CSGA324).
#
#   cd <repo>
#   vivado -mode batch -source fpga/build.tcl                 # 60 MHz chip clock
#   vivado -mode batch -source fpga/build.tcl -tclargs 50     # 50 MHz (if 60 misses timing)
#   vivado -mode batch -source fpga/build.tcl -tclargs 60 check   # timing/utilization only:
#       runs even while the pins are not verified, never writes a bitstream
#   vivado -mode batch -source fpga/build.tcl -tclargs 60 pmodb=sch   # chip pins on Pmods A+B
#       (pmodb=sch or pmodb=man: the two candidate Pmod B pinouts, fpga/pins_ab_*.xdc; not
#       verified until checked with the pin finder, fpga/pinfind/)
# Arguments after the clock may come in any order.
#
# Pins: fpga/boolean.xdc (clock, button, switches, LEDs, UART) + one Pmod pin map:
# fpga/pins_ac.xdc (default: Pmods A + C, verified) or fpga/pins_ab_<sch|man>.xdc.
#
# Optional: environment variable MT_VIVADO_THREADS (1..32) limits Vivado's thread count.
#
# Output in fpga/out/build_<MHz>[_ab_<sch|man>]/: metronome_<MHz>mhz[_ab_<sch|man>].bit,
# post-synth and post-route checkpoints, chip_funcsim.v, and reports (timing_summary.rpt,
# utilization*.rpt, clocks.rpt, io.rpt, drc.rpt, methodology.rpt). The script stops with an
# error, without writing a bitstream, if a pin file still has the PINS_NOT_VERIFIED line, if
# any port has no pin, or if timing is not met.

set mhz 60
if {$argc > 0} { set mhz [lindex $argv 0] }
if {$mhz != 60 && $mhz != 50} { error "clock must be 60 or 50 (MHz), got $mhz" }
set check_only 0
set pinmap ac
foreach arg [lrange $argv 1 end] {
    if {$arg eq "check"} {
        set check_only 1
    } elseif {[regexp {^pmodb=(sch|man)$} $arg -> v]} {
        set pinmap ab_$v
    } else {
        error "unknown argument '$arg' (expected: check, pmodb=sch, pmodb=man)"
    }
}
if {[info exists ::env(MT_VIVADO_THREADS)]} { set_param general.maxThreads $::env(MT_VIVADO_THREADS) }

set fpga [file dirname [file normalize [info script]]]
set repo [file dirname $fpga]
set tag  [expr {$pinmap eq "ac" ? "" : "_$pinmap"}]
set out  [file join $fpga out build_${mhz}${tag}]
set pinfile [file join $fpga pins_${pinmap}.xdc]
set part xc7s50csga324-1
file mkdir $out
# never leave an older bitstream behind that a failed build could be mistaken for
file delete -force [file join $out metronome_${mhz}mhz${tag}.bit]
cd $out   ;# Vivado drops side files (clockInfo.txt, ...) in the working directory

# ---------------------------------------------------------------- pins verified?
foreach f [list [file join $fpga boolean.xdc] $pinfile] {
    set fh [open $f r]
    set xdc [read $fh]
    close $fh
    if {[regexp -line {^##\s*PINS_NOT_VERIFIED\s*$} $xdc]} {
        if {$check_only} {
            puts "WARNING: [file tail $f]: pins NOT verified; check mode, no bitstream will be written."
        } else {
            error "[file tail $f]: pins not verified yet (see the file header and fpga/README.md).\
                   For timing/utilization only: -tclargs $mhz check"
        }
    }
}
puts "Metronome build: ${mhz} MHz, pin map [file tail $pinfile], output $out"

# ---------------------------------------------------------------- sources
# The chip RTL exactly as taped out, except src/mt_sram.v (IHP macros) -> fpga/mt_sram.v
# (block RAM) and no src/sram_bb.v (macro blackboxes).
set chip {project.v mt_top.v mt_spi_dbg.v mt_core.v mt_decode.v mt_alu.v mt_regfile.v
          mt_mmio.v mt_crc.v mt_periph.v mt_ports.v mt_port.v mt_pinmux.v}
foreach f $chip { read_verilog [file join $repo src $f] }
foreach f {mt_sram.v mt_uart.v mt_fifo.v mt_uart_spi_bridge.v mt_clkgen.v mt_fpga_top.v} {
    read_verilog [file join $fpga $f]
}
read_xdc [file join $fpga boolean.xdc]
read_xdc $pinfile
read_xdc [file join $fpga timing.xdc]

# ---------------------------------------------------------------- synthesis
# -retiming + PerformanceOptimized: the longest chip path (port CFG -> pin-mux claim chain ->
# port input -> start/event time, ~40 logic levels) misses 60 MHz by 4.8 ns and 50 MHz by
# 1.8 ns with the default flow; with these settings both close (fpga/README.md, "Timing").
# Retiming moves flops across logic without changing the cycle-level behaviour.
synth_design -top mt_fpga_top -part $part -generic CLK_MHZ=$mhz -retiming -directive PerformanceOptimized
write_checkpoint -force [file join $out post_synth.dcp]
report_utilization -file [file join $out utilization_synth.rpt]
# post-synthesis netlist of the chip alone (module tt_um_metronome_protocol_emu), for a
# netlist simulation that checks synthesis + retiming against the RTL (fpga/README.md)
write_verilog -force -mode funcsim -cell u_chip [file join $out chip_funcsim.v]

# every port must have a pin and an I/O standard (catches typos in boolean.xdc)
# (check mode: only a warning, Vivado then places those ports itself)
set locs {}
foreach p [get_ports] {
    set loc [get_property PACKAGE_PIN $p]
    if {$loc eq ""} {
        if {$check_only} { puts "WARNING: port $p has no PACKAGE_PIN"; continue }
        error "port $p has no PACKAGE_PIN"
    }
    lappend locs $loc
}
if {[llength [lsort -unique $locs]] != [llength $locs]} { error "two ports share a pin" }

# ---------------------------------------------------------------- implementation
# The 60 MHz margin is a few picoseconds and depends on placement (which moves with the pin
# map), so implementation is tried with several placement strategies, from the same
# synthesis, until one meets timing. Measured 2026-12-14: ExtraTimingOpt met 60 MHz for the
# A+B maps (+0.007 ns) but missed it for A+C (-0.966 ns).
set strategies {ExtraTimingOpt ExtraNetDelay_high Explore AltSpreadLogic_high EarlyBlockPlacement}
set synth_dcp [file join $out post_synth.dcp]
set attempt 0
foreach pl $strategies {
    incr attempt
    if {$attempt > 1} {
        close_design
        open_checkpoint $synth_dcp
    }
    opt_design -directive Explore
    place_design -directive $pl
    phys_opt_design -directive AggressiveExplore
    route_design -directive AggressiveExplore
    phys_opt_design -directive AggressiveExplore
    set wns [get_property SLACK [get_timing_paths -delay_type max -max_paths 1 -nworst 1]]
    set whs [get_property SLACK [get_timing_paths -delay_type min -max_paths 1 -nworst 1]]
    puts "Metronome @ ${mhz} MHz, placement $pl: setup WNS = $wns ns, hold WHS = $whs ns"
    if {$wns >= 0 && $whs >= 0} break
}
write_checkpoint -force [file join $out post_route.dcp]

report_timing_summary -max_paths 20 -file [file join $out timing_summary.rpt]
report_utilization -file [file join $out utilization.rpt]
report_utilization -hierarchical -file [file join $out utilization_hier.rpt]
report_clocks -file [file join $out clocks.rpt]
report_io -file [file join $out io.rpt]
report_drc -file [file join $out drc.rpt]
report_methodology -file [file join $out methodology.rpt]

# ---------------------------------------------------------------- timing check
puts "Metronome @ ${mhz} MHz: setup WNS = $wns ns, hold WHS = $whs ns (placement $pl)"
if {$wns < 0 || $whs < 0} {
    error "timing NOT met at ${mhz} MHz with any placement strategy (best tried last: WNS $wns,\
           WHS $whs). See [file join $out timing_summary.rpt]. Try the 50 MHz build (-tclargs 50)."
}

# ---------------------------------------------------------------- bitstream
if {$check_only} {
    puts "Check mode: timing met at ${mhz} MHz; no bitstream written."
    return
}
set bit [file join $out metronome_${mhz}mhz${tag}.bit]
write_bitstream -force $bit
puts "Bitstream: $bit"
