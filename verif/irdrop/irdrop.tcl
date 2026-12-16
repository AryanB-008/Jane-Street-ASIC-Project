# Static IR-drop analysis of the final layout with OpenROAD PSM (separate from the LibreLane
# flow, whose OpenROAD.IRDropReport step is off: RUN_IRDROP_REPORT false).
# Driven by run.sh, which sets these environment variables:
#   TECH_LEF CELL_LEF SRAM_LEF   LEFs (SRAM_LEF = the band-patched copy, see lef_band.py)
#   DEF SDC SPEF                 final layout, constraints, parasitics
#   LIBS                         liberty files of the corner (std cells + SRAM)
#   VDD                          supply voltage of the corner
#   ACT                          global switching activity per clock cycle ("" = OpenSTA default:
#                                inputs 0.1, everything else propagated through the logic)
#   SRAM_MW                      if set: override each SRAM's power (mW) for the analysis
#   SOURCE                       where the supply enters the tile's Metal4 stripes:
#                                  FULL   every node of the top routing layer is ideal (optimistic)
#                                  STRAPS PSM's strap-based source model
#                                  EDGE2  both ends (top + bottom die edge) of every stripe
#                                  EDGE_T / EDGE_B  only the top / only the bottom end
#                                  (worst case: one strap along one tile edge)
#   OUT                          output directory
foreach f $::env(TECH_LEF) { read_lef $f }
foreach f $::env(CELL_LEF) { read_lef $f }
foreach f $::env(SRAM_LEF) { read_lef $f }
foreach f $::env(LIBS) { read_liberty $f }
read_def $::env(DEF)
read_sdc $::env(SDC)
read_spef $::env(SPEF)

set out $::env(OUT)
file mkdir $out

if { $::env(ACT) ne "" } {
    # every net toggles with this probability per clock cycle (sequential outputs too)
    set_power_activity -global -activity $::env(ACT)
    set_power_activity -input -activity $::env(ACT)
}
report_power > $out/power.rpt
report_power -instances [get_cells -hierarchical *u_mem*] >> $out/power.rpt

if { [info exists ::env(SRAM_MW)] && $::env(SRAM_MW) ne "" } {
    foreach inst [get_cells -hierarchical *u_mem] {
        set_pdnsim_inst_power -inst [get_full_name $inst] -power [expr {$::env(SRAM_MW) * 1e-3}]
    }
}

# Voltage-source file (PSM format "x,y,size,voltage" in um / V): a 2 um source at the chosen
# end(s) of every full-height Metal4 stripe of the net.
proc write_vsrc {net v file ends} {
    set block [ord::get_db_block]
    set dbu [$block getDbUnitsPerMicron]
    set die [$block getDieArea]
    set dh [expr {[$die yMax] - [$die yMin]}]
    set fh [open $file w]
    set n 0
    foreach sw [[$block findNet $net] getSWires] {
        foreach w [$sw getWires] {
            if { [$w isVia] } { continue }
            if { [[$w getTechLayer] getName] ne "Metal4" } { continue }
            if { [$w yMax] - [$w yMin] < 0.9 * $dh } { continue }
            set x [expr {([$w xMin] + [$w xMax]) / 2.0 / $dbu}]
            foreach e $ends {
                if { $e eq "B" } { set y [expr {[$w yMin] / double($dbu) + 1.0}] }
                if { $e eq "T" } { set y [expr {[$w yMax] / double($dbu) - 1.0}] }
                puts $fh [format "%.3f,%.3f,2,%s" $x $y $v]
                incr n
            }
        }
    }
    close $fh
    puts "vsrc $net: $n sources ($ends) -> $file"
}

foreach {net v} [list VPWR $::env(VDD) VGND 0] {
    set_pdnsim_net_voltage -net $net -voltage $v
    set src_args [list]
    switch $::env(SOURCE) {
        EDGE2  { write_vsrc $net $v $out/vsrc-$net.loc {B T}; lappend src_args -vsrc $out/vsrc-$net.loc }
        EDGE_T { write_vsrc $net $v $out/vsrc-$net.loc {T};   lappend src_args -vsrc $out/vsrc-$net.loc }
        EDGE_B { write_vsrc $net $v $out/vsrc-$net.loc {B};   lappend src_args -vsrc $out/vsrc-$net.loc }
        default { lappend src_args -source_type $::env(SOURCE) }
    }
    puts "=== check_power_grid $net"
    catch { check_power_grid -net $net -error_file $out/check-$net.rpt } msg
    puts "check_power_grid $net: $msg"
    puts "=== analyze_power_grid $net"
    if { [catch { analyze_power_grid -net $net -voltage_file $out/voltage-$net.csv \
                      -error_file $out/error-$net.rpt -allow_reuse {*}$src_args } err] } {
        puts "ANALYZE_FAILED $net: $err"
        # the stock-LEF control run is expected to fail on VPWR; carry on with VGND there
        if { ![info exists ::env(CONTROL)] } { exit 1 }
    }
}
