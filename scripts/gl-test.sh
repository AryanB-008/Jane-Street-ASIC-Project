#!/usr/bin/env bash
# Gate-level simulation of the full chip (Plan 3, Task 5): runs the full-chip cocotb suites
# (tt_top, system, proto_*, i2c_*, all_four) against a gate-level netlist, with the IHP
# SG13CMOS5L standard-cell Verilog models and the SRAM macro Verilog models, both straight from
# the PDK under $PDK_ROOT (test/sram_model holds byte-identical copies of the same SRAM models).
#   scripts/gl-test.sh [netlist.v] [suite ...]
# netlist.v: a flat netlist with top tt_um_metronome_protocol_emu and no power pins, e.g. the
#   LibreLane final/nl/*.nl.v from a CI gds run, or a local synthesis:
#     SYNTH_ONLY=1 SYNTH_STRATEGY="AREA 2" scripts/place-estimate.sh /tmp/syn
#     scripts/gl-test.sh /tmp/syn/netlist.nl.v
#   Default: test/gate_level_netlist.v (where the TT gl_test action copies the CI netlist).
#   Another path is symlinked to test/gate_level_netlist.v (git-ignored), because test/Makefile
#   reads the netlist from there with GATES=yes.
# suite: names from the list below (default: all). Each suite has its own build directory
#   test/sim_build/gl_<suite>, so they run in parallel (JOBS=<n> overrides scripts/jobs.sh).
# Logs: test/sim_build/logs/gl_<suite>.log; prints PASS/FAIL and the runtime of each suite.
# Same tests as RTL. They read GATES=yes (system_util.GL): no hierarchical peeking into the
# design, and the register file is not zeroed at reset (see the GL note in test/README.md).
set -uo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$REPO/scripts/env.sh"
# tools/ and the PDK live in the main checkout (git worktrees have no tools/ of their own)
if [ ! -d "$PDK_ROOT" ]; then
  MAIN=$(cd "$REPO" && git rev-parse --path-format=absolute --git-common-dir | sed 's#/.git$##')
  source "$MAIN/scripts/env.sh"; export MT_REPO="$REPO"
fi

NL=$REPO/test/gate_level_netlist.v
if [ $# -gt 0 ] && [[ "$1" == *.v ]]; then
  SRC_NL=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
  [ -f "$SRC_NL" ] || { echo "no netlist $1"; exit 2; }
  [ "$SRC_NL" != "$NL" ] && ln -sfn "$SRC_NL" "$NL"
  shift
fi
[ -e "$NL" ] || { echo "no netlist: give one, or put it at test/gate_level_netlist.v"; exit 2; }
grep -q "^module tt_um_metronome_protocol_emu" "$NL" \
  || { echo "$NL has no module tt_um_metronome_protocol_emu"; exit 2; }

# SRAM models from the PDK (same set as SRAM_MODELS in test/Makefile)
SV=$PDK_ROOT/$PDK/libs.ref/sg13cmos5l_sram/verilog
PDK_SRAM="$SV/RM_IHPSG13_1P_core_behavioral_bm_bist.v $SV/RM_IHPSG13_1P_1024x32_c2_bm_bist.v \
$SV/RM_IHPSG13_1P_2048x32_c2_bm_bist.v $SV/RM_IHPSG13_2P_core_behavioral_ideal.v $SV/RM_IHPSG13_2P_64x32_c2.v"

# name | make arguments (TB=tb, WAVES=0, GATES=yes added below)
ALL=$(cat <<'S'
tt_top|TESTS=test
system|TESTS=test_system
proto_spi|TESTS=test_protocols COCOTB_TEST_FILTER=test_spi
proto_uart_echo|TESTS=test_protocols COCOTB_TEST_FILTER=test_uart_echo
proto_uart_hello|TESTS=test_protocols COCOTB_TEST_FILTER=test_uart_hello
proto_uart_tx|TESTS=test_protocols COCOTB_TEST_FILTER=test_uart_tx
proto_uart_rx|TESTS=test_protocols COCOTB_TEST_FILTER=test_uart_rx
i2c_sim|TESTS=test_i2c COCOTB_TEST_FILTER=test_i2c_fast
i2c_400k|TESTS=test_i2c COCOTB_TEST_FILTER=test_i2c_eeprom_400k
i2c_100k|TESTS=test_i2c COCOTB_TEST_FILTER=test_i2c_eeprom_100k
all_four|TESTS=test_all_four
S
)
if [ $# -gt 0 ]; then
  SUITES=$(for s in "$@"; do echo "$ALL" | grep "^$s|" || { echo "unknown suite $s" >&2; exit 2; }; done) || exit 2
else
  SUITES=$ALL
fi
JOBS=${JOBS:-$("$REPO/scripts/jobs.sh" 1200)}
LOG="$REPO/test/sim_build/logs"; mkdir -p "$LOG"
echo "netlist: $(readlink -f "$NL")  ($(grep -c 'sg13cmos5l_' "$NL") cells); $JOBS parallel jobs"

gl_suite() {
  local name=${1%%|*} args=${1#*|} t0=$SECONDS rc=0
  ( cd "$REPO" && GATES=yes make -s -C test SIM=icarus TB=tb WAVES=0 GATES=yes $args \
      SIM_BUILD=sim_build/gl_$name SRAM_MODELS="$PDK_SRAM" RESULTS="$LOG/gl_$name.results.xml" ) \
      >"$LOG/gl_$name.log" 2>&1 || rc=1
  grep -qE 'FAIL=[1-9]|[0-9]+ failed' "$LOG/gl_$name.log" && rc=1
  local res=$(grep -oE 'TESTS=[0-9]+ PASS=[0-9]+ FAIL=[0-9]+ SKIP=[0-9]+' "$LOG/gl_$name.log" | tail -1)
  printf "%-5s %-17s %5ds  %s\n" "$([ $rc = 0 ] && echo PASS || echo FAIL)" "$name" \
    $((SECONDS - t0)) "${res:-no cocotb summary, see test/sim_build/logs/gl_$name.log}"
  return $rc
}
export -f gl_suite; export REPO LOG PDK_SRAM
echo "$SUITES" | xargs -P "$JOBS" -I{} bash -c 'gl_suite "$@"' _ {}
rc=$?
[ $rc -eq 0 ] && echo "All gate-level suites passed." || echo "Some gate-level suites FAILED."
exit $rc
