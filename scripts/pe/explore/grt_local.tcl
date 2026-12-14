# Local global routing (+ optional few detailed-routing iterations) on a saved LibreLane odb,
# with the same commands as LibreLane 3.1's grt.tcl / drt.tcl (OpenROAD 26.4).
# env: ODB OUT [MINL=Metal1] [CLKMINL=Metal2] [ADJ=0.3] [DROP_OBS=0] [DRT_ITERS=0] [THREADS=4]
#      [LAYER_ADJ="a1 a2 a3 a4" per-layer adjustments Metal1..Metal4, optional]
proc envd {n d} { if {[info exists ::env($n)]} { return $::env($n) } ; return $d }
set out [envd OUT /tmp/grt_local]
file mkdir $out
set_thread_count [envd THREADS 4]
read_db $::env(ODB)
set block [ord::get_db_block]
if {[envd DROP_OBS 0]} {
  foreach ob [$block getObstructions] {
    set bb [$ob getBBox]
    if {[[$bb getTechLayer] getName] eq "Metal4"} {
      puts "drop obstruction [$bb xMin] [$bb yMin] [$bb xMax] [$bb yMax]"
      odb::dbObstruction_destroy $ob
    }
  }
}
set_routing_layers -signal [envd MINL Metal1]-Metal4 -clock [envd CLKMINL Metal2]-Metal4
set_global_routing_layer_adjustment * [envd ADJ 0.3]
if {[info exists ::env(LAYER_ADJ)]} {
  foreach l {Metal1 Metal2 Metal3 Metal4} a $::env(LAYER_ADJ) {
    if {$a ne ""} { set_global_routing_layer_adjustment $l $a }
  }
}
set_macro_extension 0
global_route -congestion_iterations 50 -verbose -allow_congestion \
  -congestion_report_file $out/congestion.rpt
write_guide $out/after_grt.guide
write_db $out/grt.odb
set n [envd DRT_ITERS 0]
if {$n > 0} {
  detailed_route -droute_end_iter $n -or_seed 42 -verbose 1 \
    -output_drc $out/drt.drc -drc_report_iter_step 1
  write_db $out/drt.odb
}
