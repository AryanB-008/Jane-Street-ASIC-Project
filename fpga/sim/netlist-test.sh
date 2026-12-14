#!/usr/bin/env bash
# Netlist check of the Vivado build: runs the full-chip cocotb suites (the same ones
# scripts/gl-test.sh runs on the ASIC netlist) and the FPGA wrapper bench against the chip as
# Vivado synthesized it (with retiming), using Vivado's own primitive models (unisims).
#   fpga/sim/netlist-test.sh [60|50] [suite ...]
# Needs a build first: vivado -mode batch -source fpga/build.tcl -tclargs <MHz> [check]
# (writes fpga/out/build_<MHz>/chip_funcsim.v). Icarus only. Suites run in parallel
# (JOBS=<n> overrides scripts/jobs.sh); logs in fpga/sim/sim_build/logs/net<MHz>_<suite>.log.
set -uo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
source "$REPO/scripts/env.sh"
if ! command -v cocotb-config >/dev/null; then    # git worktree: tools live in the main checkout
  MAIN=$(cd "$REPO" && git rev-parse --path-format=absolute --git-common-dir | sed 's#/.git$##')
  source "$MAIN/scripts/env.sh"; export MT_REPO="$REPO"
fi
MHZ=60
if [ $# -gt 0 ] && [[ "$1" =~ ^(60|50)$ ]]; then MHZ=$1; shift; fi
NL=$REPO/fpga/out/build_$MHZ/chip_funcsim.v
[ -f "$NL" ] || { echo "no netlist $NL (run fpga/build.tcl -tclargs $MHZ first)"; exit 2; }
VIV=${XILINX_VIVADO:-$(cd "$(dirname "$(command -v vivado)")/.." && pwd)}
[ -d "$VIV/data/verilog/src/unisims" ] || { echo "Vivado unisims not found (vivado on PATH?)"; exit 2; }
export XILINX_VIVADO=$VIV NL MHZ

ALL=$(cat <<'S'
fpga_wrapper|
tt_top|TESTS=test
system|TESTS=test_system
proto_spi|TESTS=test_protocols COCOTB_TEST_FILTER=test_spi
proto_uart_echo|TESTS=test_protocols COCOTB_TEST_FILTER=test_uart_echo
proto_uart_hello|TESTS=test_protocols COCOTB_TEST_FILTER=test_uart_hello
proto_uart_tx|TESTS=test_protocols COCOTB_TEST_FILTER=test_uart_tx
proto_uart_rx|TESTS=test_protocols COCOTB_TEST_FILTER=test_uart_rx
i2c_sim|TESTS=test_i2c COCOTB_TEST_FILTER=test_i2c_fast
all_four|TESTS=test_all_four
S
)
if [ $# -gt 0 ]; then
  SUITES=$(for s in "$@"; do echo "$ALL" | grep "^$s|" || { echo "unknown suite $s" >&2; exit 2; }; done) || exit 2
else
  SUITES=$ALL
fi
JOBS=${JOBS:-$("$REPO/scripts/jobs.sh" 1500)}
LOG="$REPO/fpga/sim/sim_build/logs"; mkdir -p "$LOG"
export REPO LOG
echo "netlist: $NL; $JOBS parallel jobs"

net_suite() {
  local name=${1%%|*} args=${1#*|} t0=$SECONDS rc=0 log="$LOG/net${MHZ}_${1%%|*}.log"
  if [ "$name" = fpga_wrapper ]; then
    ( cd "$REPO" && MT_CHIP_NETLIST=1 make -s -C fpga/sim WAVES=0 CHIP_NETLIST="$NL" \
        SIM_BUILD=sim_build/net${MHZ}_$name RESULTS="$LOG/net${MHZ}_$name.results.xml" ) >"$log" 2>&1 || rc=1
  else
    # test/Makefile in gate-level mode (GATES=yes: the tests do not peek into the design and
    # zero the register file through the chip, as for the ASIC netlist), with VERILOG_SOURCES
    # and COMPILE_ARGS given on the command line, which replaces the Makefile's lists (IHP
    # cell and SRAM models): the Vivado netlist, glbl, unisims and the testbench only.
    ( cd "$REPO" && GATES=yes make -s -C test SIM=icarus TB=tb WAVES=0 GATES=yes $args \
        VERILOG_SOURCES="$NL $XILINX_VIVADO/data/verilog/src/glbl.v $REPO/test/tb.v" \
        COMPILE_ARGS="-DSIM -DFUNCTIONAL -DNO_WAVES -DGL_TEST -I$REPO/src -y $XILINX_VIVADO/data/verilog/src/unisims -s glbl" \
        SIM_BUILD=sim_build/net${MHZ}_$name RESULTS="$LOG/net${MHZ}_$name.results.xml" ) >"$log" 2>&1 || rc=1
  fi
  grep -qE 'FAIL=[1-9]|[0-9]+ failed' "$log" && rc=1
  local res=$(grep -oE 'TESTS=[0-9]+ PASS=[0-9]+ FAIL=[0-9]+ SKIP=[0-9]+' "$log" | tail -1)
  [ -z "$res" ] && rc=1
  printf "%-5s %-17s %5ds  %s\n" "$([ $rc = 0 ] && echo PASS || echo FAIL)" "$name" \
    $((SECONDS - t0)) "${res:-no cocotb summary, see $log}"
  return $rc
}
export -f net_suite
echo "$SUITES" | xargs -P "$JOBS" -I{} bash -c 'net_suite "$@"' _ {}
rc=$?
[ $rc -eq 0 ] && echo "All netlist suites passed ($MHZ MHz build)." || echo "Some netlist suites FAILED ($MHZ MHz build)."
exit $rc
