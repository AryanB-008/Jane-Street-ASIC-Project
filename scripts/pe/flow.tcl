# Local approximation of the LibreLane 3.1 Classic flow from floorplan to post-CTS timing
# repair (steps 13-38 of a TT run), for area/utilization estimates. Driven by place-estimate.sh
# through environment variables (PE_*). Works with the 2024 OpenROAD in tools/eda.
proc env {name {default ""}} {
    if {[info exists ::env($name)] && $::env($name) ne ""} { return $::env($name) }
    return $default
}
set PDKREF  [env PE_PDKREF]
set OUT     [env PE_OUT]
set PERIOD  [env PE_PERIOD 16.667]
set UNC     [env PE_UNCERTAINTY 0.25]
set HOLDM   [env PE_HOLD_MARGIN 0.1]
set SETUPM  [env PE_SETUP_MARGIN 0.05]
set DENS    [expr [env PE_DENSITY 60] / 100.0]
set TIEFAN  [env PE_TIE_FANOUT 1]
set ROWAREA [env PE_ROW_AREA]
set_thread_count [env PE_THREADS 2]

proc say {msg} { puts "PE: $msg" }

read_lef $PDKREF/sg13cmos5l_stdcell/lef/sg13cmos5l_tech.lef
read_lef $PDKREF/sg13cmos5l_stdcell/lef/sg13cmos5l_stdcell.lef
foreach m [env PE_MACRO_CELLS] { read_lef $PDKREF/sg13cmos5l_sram/lef/$m.lef }

define_corners fast slow typ
array set CLIB {fast fast_1p32V_m40C slow slow_1p08V_125C typ typ_1p20V_25C}
array set SLIB {fast fast_1p32V_m55C slow slow_1p08V_125C typ typ_1p20V_25C}
foreach c {fast slow typ} {
    read_liberty -corner $c $PDKREF/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_$CLIB($c).lib
    foreach m [env PE_MACRO_CELLS] {
        read_liberty -corner $c $PDKREF/sg13cmos5l_sram/lib/${m}_$SLIB($c).lib
    }
}
set FROM_CTS [env PE_FROM_CTS]
if {$FROM_CTS ne ""} {
    read_db $FROM_CTS
} else {
    read_verilog [env PE_NETLIST]
    link_design tt_um_metronome_protocol_emu
    read_def -floorplan_initialize [env PE_FPDEF]
}

# --- base.sdc as LibreLane resolves it for this design
set clk_port [get_ports clk]
create_clock -name clk -period $PERIOD $clk_port
set ins [lsearch -all -inline -not -exact [all_inputs] $clk_port]
set_driving_cell -lib_cell sg13cmos5l_buf_4 -pin X [all_inputs]
set_max_fanout 10 [current_design]
set_input_delay  [expr $PERIOD * 0.2] -clock [get_clocks clk] $ins
set_output_delay [expr $PERIOD * 0.2] -clock [get_clocks clk] [all_outputs]
set_load 0.006 [all_outputs]
set_clock_uncertainty $UNC [get_clocks clk]
set_clock_transition 0.15 [get_clocks clk]
set_timing_derate -early 0.95
set_timing_derate -late 1.05
set_propagated_clock [all_clocks]

set_dont_use {sg13cmos5l_lgcp_1 sg13cmos5l_sighold sg13cmos5l_slgcp_1 sg13cmos5l_sdfbbp_1 sg13cmos5l_dfrbp_2}
set_routing_layers -signal Metal2-Metal4 -clock Metal2-Metal4
# PE_OBS_M4=1: Metal4 routing obstruction over every SRAM macro (config.json ROUTING_OBSTRUCTIONS;
# LibreLane adds it before global placement and removes it after detailed routing)
if {[env PE_OBS_M4 0]} {
    set m4 [[ord::get_db_tech] findLayer Metal4]
    foreach inst [[ord::get_db_block] getInsts] {
        if {[[$inst getMaster] isBlock]} {
            set b [$inst getBBox]
            odb::dbObstruction_create [ord::get_db_block] $m4 [$b xMin] [$b yMin] [$b xMax] [$b yMax]
        }
    }
}
if {[catch {set_wire_rc -signal -layers {Metal2 Metal3 Metal4}}]} { set_wire_rc -signal -layer Metal3 }
if {[catch {set_wire_rc -clock -layers {Metal2 Metal3 Metal4}}]} { set_wire_rc -clock -layer Metal3 }

proc area_report {tag} {
    set block [ord::get_db_block]
    set mov 0.0; set fixed 0.0
    array set cat {}
    foreach inst [$block getInsts] {
        set m [$inst getMaster]
        set a [expr [$m getWidth] * [$m getHeight] / 1e6]
        if {[$m isBlock]} { set fixed [expr $fixed + $a]; continue }
        set mov [expr $mov + $a]
        set n [$inst getName]; set mn [$m getName]
        if {[string match hold* $n]} { set k hold
        } elseif {[regexp {^(clkbuf|clkload|delaybuf|clkinv|cts)} $n]} { set k clock
        } elseif {[string match *tie* $mn]} { set k tie
        } elseif {[regexp {_df} $mn]} { set k flop
        } elseif {[regexp {^(wire|max_cap|max_length|fanout|load_slew|split|rebuffer|input|output|place|rsz|repeater)} $n]} { set k repair
        } elseif {[regexp {_(buf|dlygate)} $mn]} { set k synth_buf
        } else { set k logic }
        if {![info exists cat($k)]} { set cat($k) 0.0; set cnt($k) 0 }
        set cat($k) [expr $cat($k) + $a]; incr cnt($k)
    }
    set s "AREA $tag movable=[format %.0f $mov] util_rows=[format %.2f [expr 100.0*$mov/$::ROWAREA]]%"
    foreach k [lsort [array names cat]] { append s " $k=[format %.0f $cat($k)]/$cnt($k)" }
    say $s
}
proc timing_report {tag} {
    estimate_parasitics -placement
    set s "TIMING $tag"
    foreach c {slow typ fast} {
        set ws [sta::worst_slack_cmd max]
        catch { set ws [sta::worst_slack_corner [sta::find_corner $c] max] }
        set hs [sta::worst_slack_cmd min]
        catch { set hs [sta::worst_slack_corner [sta::find_corner $c] min] }
        append s " setup_$c=[format %.3f [expr $ws / 1e-9]] hold_$c=[format %.3f [expr $hs / 1e-9]]"
    }
    say $s
}

if {$FROM_CTS eq ""} {
# --- global placement (LibreLane step 29: not timing-driven)
# The newer GPL in CI raises a too-low target to the uniform density (GPL-0302 warning); the
# 2024 GPL stops with an error instead, so do the same adjustment here.
set std 0.0
foreach inst [[ord::get_db_block] getInsts] {
    set m [$inst getMaster]
    if {![$m isBlock]} { set std [expr $std + [$m getWidth] * [$m getHeight] / 1e6] }
}
set uni [expr ceil(100.0 * $std / $ROWAREA + 2) / 100.0]
if {$uni > $DENS} { say "GPL target density $DENS too low, using uniform $uni"; set DENS $uni }
if {$DENS > 0.99} { set DENS 0.99 }
set gpl_args [list -density $DENS]
# CI (LibreLane 3.1 default PL_ROUTABILITY_DRIVEN=1) places routability-driven, with the GRT
# layer adjustment set first; GPL_CELL_PADDING (sites) is split left/right as in gpl.tcl.
if {[env PE_ROUTABILITY 0]} {
    foreach l {Metal2 Metal3 Metal4} { set_global_routing_layer_adjustment $l [env PE_GRT_ADJ 0.3] }
    lappend gpl_args -routability_driven
}
set gpad [expr int([env PE_GPL_PAD 0]) / 2]
if {$gpad > 0} { lappend gpl_args -pad_left $gpad -pad_right $gpad }
set dpad [expr int([env PE_DPL_PAD 0]) / 2]
if {$dpad > 0} { set_placement_padding -global -left $dpad -right $dpad }
global_placement {*}$gpl_args
area_report gpl

# --- RepairDesignPostGPL (step 33)
estimate_parasitics -placement
buffer_ports -inputs -buffer_cell sg13cmos5l_buf_1
repair_design -slew_margin 20 -cap_margin 20
if {$TIEFAN} {
    repair_tie_fanout sg13cmos5l_tielo/L_LO
    repair_tie_fanout sg13cmos5l_tiehi/L_HI
}
detailed_placement -max_displacement {500 100}
area_report repair_design

# --- CTS (step 36)
estimate_parasitics -placement
configure_cts_characterization
set cts_args [list -buf_list {sg13cmos5l_buf_8 sg13cmos5l_buf_4 sg13cmos5l_buf_2} -root_buf sg13cmos5l_buf_16 -sink_clustering_enable]
if {[catch {clock_tree_synthesis {*}$cts_args -apply_ndr half}]} { clock_tree_synthesis {*}$cts_args }
set_propagated_clock [all_clocks]
estimate_parasitics -placement
detailed_placement -max_displacement {500 100}
write_db $OUT/cts.odb
}
area_report cts
timing_report pre_repair

# --- ResizerTimingPostCTS (step 38)
estimate_parasitics -placement
# (the 2024 resizer has one -slack_margin; LibreLane 3.1 passes -setup_margin/-hold_margin)
repair_timing -setup -slack_margin $SETUPM -max_buffer_percent 50
repair_timing -hold -slack_margin $HOLDM -max_buffer_percent 50
area_report final
if {[catch {detailed_placement -max_displacement {500 100}}]} {
    say "DPL failed (legalization did not converge, as in gds #3)"
} else {
    say "DPL ok"
}
timing_report final

# --- Routing estimate (scripts/route-estimate.sh): PDN as in CI, then global routing with
# CI's settings (LibreLane grt.tcl: GRT_ADJUSTMENT 0.3 on every layer, signal and clock on
# Metal2-Metal4, -congestion_iterations 50 -verbose -allow_congestion), optionally a few
# detailed-routing iterations (PE_DRT_ITERS).
if {[env PE_ROUTE 0]} {
    # PDN (src/pdn_cfg.tcl with PDN_MULTILAYER 0): Metal1 follow-pin rails, Metal4 stripes
    # (config.json PDN_V*), rail-to-stripe via stacks. The SRAM stripes that
    # Project.ExtendPowerStripes adds run over the macros, which block routing anyway.
    add_global_connection -net VPWR -pin_pattern {^VDD$} -power
    add_global_connection -net VGND -pin_pattern {^VSS$} -ground
    add_global_connection -net VPWR -pin_pattern {^VDD!$}
    add_global_connection -net VPWR -pin_pattern {^VDDARRAY!$}
    add_global_connection -net VGND -pin_pattern {^VSS!$}
    if {[llength [info commands global_connect]]} { global_connect }
    set_voltage_domain -name CORE -power VPWR -ground VGND
    define_pdn_grid -name stdcell_grid -starts_with POWER -voltage_domain CORE
    add_pdn_stripe -grid stdcell_grid -layer Metal4 -width 2.1 -pitch 44.96 -offset 6.15 \
        -spacing 3.52 -starts_with POWER
    add_pdn_stripe -grid stdcell_grid -layer Metal1 -width 0.44 -followpins
    add_pdn_connect -grid stdcell_grid -layers "Metal1 Metal4"
    if {[catch {pdngen} e]} { say "pdngen: $e" }

    foreach l {Metal2 Metal3 Metal4} { set_global_routing_layer_adjustment $l [env PE_GRT_ADJ 0.3] }
    # PE_RT_MIN=Metal1: also route signals on Metal1 (config.json RT_MIN_LAYER)
    foreach l {Metal1} { set_global_routing_layer_adjustment $l [env PE_GRT_ADJ 0.3] }
    set_routing_layers -signal [env PE_RT_MIN Metal2]-Metal4 -clock Metal2-Metal4
    global_route -congestion_iterations 50 -verbose -allow_congestion -guide_file $OUT/route.guide
    say "GRT done"
    write_db $OUT/grt.odb
    # instance dump for the hotspot map (scripts/pe/hotspots.py): name master bbox nets...
    set f [open $OUT/insts.txt w]
    foreach inst [[ord::get_db_block] getInsts] {
        set b [$inst getBBox]
        set nets {}
        foreach it [$inst getITerms] {
            set n [$it getNet]
            if {$n ne "NULL" && [$n getSigType] eq "SIGNAL"} { lappend nets [$n getName] }
        }
        puts $f "[$inst getName] [[$inst getMaster] getName] [$b xMin] [$b yMin] [$b xMax] [$b yMax] [join $nets { }]"
    }
    close $f
    set iters [env PE_DRT_ITERS 0]
    if {$iters > 0} {
        detailed_route -guide $OUT/route.guide -droute_end_iter $iters -or_seed 42 -verbose 1 \
            -bottom_routing_layer [env PE_RT_MIN Metal2] -top_routing_layer Metal4 -output_drc $OUT/drt.drc
        say "DRT done"
    }
}
