# Detailed routing for a few iterations on an odb written by grt_local.tcl (guides are in the odb),
# with LibreLane 3.1's detailed_route options. env: ODB OUT ITERS [MINL=Metal1] [THREADS=4]
proc envd {n d} { if {[info exists ::env($n)]} { return $::env($n) } ; return $d }
set out $::env(OUT)
file mkdir $out
set_thread_count [envd THREADS 4]
read_db $::env(ODB)
set_routing_layers -signal [envd MINL Metal1]-Metal4 -clock [envd CLKMINL Metal2]-Metal4
detailed_route -droute_end_iter $::env(ITERS) -or_seed 42 -verbose 1 \
  -output_drc $out/drt.drc -drc_report_iter_step 1
write_db $out/drt.odb
