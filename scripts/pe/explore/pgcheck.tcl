# Power-grid connectivity (what IRDropReport's analyze_power_grid needs) on an odb. env: ODB
read_db $::env(ODB)
foreach net {VPWR VGND} {
  if {[catch {check_power_grid -net $net -error_file /tmp/pg_$net.rpt} err]} {
    puts "PGCHECK $net FAILED: $err"
  } else {
    puts "PGCHECK $net OK"
  }
}
