# IRDropReport-like power-grid analysis on a placed odb (no SPEF: wire RC estimate).
# env: ODB LIBS (space-separated liberty files, typ corner)
foreach l $::env(LIBS) { read_liberty $l }
read_db $::env(ODB)
foreach {net v} {VPWR 1.2 VGND 0} {
  set_pdnsim_net_voltage -net $net -voltage $v
  if {[catch {analyze_power_grid -net $net -error_file /tmp/psm_$net.rpt} err]} {
    puts "PSMCHECK $net FAILED: $err"
  } else {
    puts "PSMCHECK $net OK"
  }
}
