#!/usr/bin/env bash
# mcy "sim" test: run a cocotb lockstep suite with the mutated module.
#   test_sim.sh <module> <suite>      (run by mcy in tasks/<id>/, input.txt = one mutation)
# Writes "1 PASS" (every test passed: the mutant survived) or "1 FAIL" (killed) to output.txt.
# Suite "lockstep" (every module): all on tb_core, RTL vs ISS every instruction and every pad
# every cycle:
#   test_core        12 directed core tests (C programs, faults, WAIT, threads, GPIO)
#   test_core_ports  20 directed port programs + random port programs (rgen_ports) on the
#                    coverage-selected seeds (test/selected_port_seeds.txt) and MUT_PORT_SEEDS (0-2)
#   test_core_random random programs with timed-port atoms (RANDOM_PORTS=1) on the coverage-
#                    selected seeds (test/selected_seeds.txt) and MUT_RANDOM_SEEDS (0-4)
# About 18 s per mutant that survives (killed ones are often faster).
# Suite "lockstep2" = "lockstep" + test_core_illegal, test_core_threads, test_core_pinmux (the
# tests added for the gaps the first campaign found); "system2" = "system" + test_debug_threads.
# Suite "lockstep3" = "lockstep2" + test_core_ports_gaps (the mt_port corners the second campaign
# left: times near 2^31 and the wrap, long PERIOD/WAIT counts, every WIDTH, CFG writes in the
# start cycle, LATE sweep), with its 131k-cycle test (PORT_GAPS_LONG=1); about 50 s more.
# Suite "system" (run by mcy only for mutants "lockstep" did not kill), on the full chip (tb):
#   test_system (SPI load/debug port, 12 tests), test_i2c (test_i2c_fast), test_protocols (UART
#   and SPI C drivers vs device models + sigrok, 26 tests), test_sniff (edge capture).
#   A few minutes per mutant.
# Each task runs in a private copy of the repo layout (symlinks; mutated src/, own
# test/sim_build/), because some tests write fixed paths under test/sim_build.
exec 2>&1
set -u
MOD=$1; SUITE=$2
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
# mcy's launcher puts OSS CAD Suite's bin (its own python, cocotb, vvp wrapper) first on PATH
# and sets PYTHONHOME etc. for its bundled python; undo that, as for every other cocotb run
unset PYTHONEXECUTABLE PYTHONHOME PYTHONNOUSERSITE SSL_CERT_FILE
source "$REPO/scripts/env.sh"
bash "$HERE/mutate_one.sh" "$MOD" mutated.v || { echo "1 FAIL" > output.txt; exit 0; }
R="$PWD/repo"
rm -rf "$R"; mkdir -p "$R/test" "$R/src"
for f in "$REPO"/test/*; do [ "$(basename "$f")" = sim_build ] || ln -s "$f" "$R/test/"; done
for d in model sw tools scripts; do ln -s "$REPO/$d" "$R/$d"; done
ln -s "$REPO"/src/* "$R/src/"
rm -f "$R/src/$MOD.v"; cp mutated.v "$R/src/$MOD.v"
export PYTHONDONTWRITEBYTECODE=1
# MUT_SIM_SYS=verilator runs the full-chip suites on Verilator (one build of tb per mutant,
# shared by those suites); the lockstep suite always runs on Icarus. Spot check 2026-12-13:
# same PASS/FAIL as Icarus on the unmutated design and 5 mt_core mutants, 2.5x faster.
run() {   # one cocotb run; 0 if every test passed
  local sim=icarus build="$PWD/build_$1" extra=""
  case "$1" in lockstep) ;; *) if [ "${MUT_SIM_SYS:-icarus}" = verilator ]; then
    # the mutated module is a Yosys netlist: its lint warnings must not stop the build
    sim=verilator; build="$PWD/build_vl_tb"; extra=-Wno-fatal; fi ;; esac
  timeout "${MUT_TIMEOUT:-900}" make -s -C "$R/test" SIM=$sim WAVES=0 EXTRA_ARGS="$extra" \
      SIM_BUILD="$build" RESULTS="$PWD/results_$1.xml" "${@:2}" > "sim_$1.log" 2>&1
  grep -qE 'TESTS=[0-9]+ PASS=[0-9]+ FAIL=0 ' "sim_$1.log"
}
ok=1
case "$SUITE" in
  lockstep|lockstep2|lockstep3)
    T=test_core,test_core_ports,test_core_random
    # lockstep2 = lockstep + the tests written for the gaps mutation testing found
    [ "$SUITE" != lockstep ] && T=$T,test_core_illegal,test_core_threads,test_core_pinmux
    [ "$SUITE" = lockstep3 ] && T=$T,test_core_ports_gaps
    run lockstep TB=tb_core TESTS=$T RANDOM_PORTS=1 PORT_GAPS_LONG=1 \
        "RANDOM_SEEDS=$(paste -sd, "$REPO/test/selected_seeds.txt"),${MUT_RANDOM_SEEDS:-0-4}" \
        "PORT_SEEDS=$(grep -v '^#' "$REPO/test/selected_port_seeds.txt" | paste -sd,),${MUT_PORT_SEEDS:-0-2}" \
      || ok=0 ;;
  system|system2)
    run system TB=tb TESTS=test_system || ok=0
    [ $ok = 1 ] && [ "$SUITE" = system2 ] && { run dbg TB=tb TESTS=test_debug_threads || ok=0; }
    [ $ok = 1 ] && { run i2c TB=tb TESTS=test_i2c COCOTB_TEST_FILTER=test_i2c_fast || ok=0; }
    [ $ok = 1 ] && { run proto TB=tb TESTS=test_protocols || ok=0; }
    [ $ok = 1 ] && [ -f "$REPO/test/test_sniff.py" ] && { run sniff TB=tb TESTS=test_sniff || ok=0; } ;;
  *) echo "unknown suite $SUITE"; exit 1 ;;
esac
[ $ok = 1 ] && echo "1 PASS" > output.txt || echo "1 FAIL" > output.txt
rm -rf build_* repo/test/sim_build
exit 0
