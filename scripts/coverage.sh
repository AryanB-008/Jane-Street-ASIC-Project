#!/usr/bin/env bash
# Code coverage (line/block, toggle, expression) of the cocotb regression on Verilator (Plan 2, Task 10).
#   scripts/coverage.sh [JOBS]        RANDOM_COUNT=<n> (default 200) random lockstep seeds,
#                                      RANDOM_PORT_COUNT=<n> (default 100) with timed-port atoms,
#                                      PORT_COUNT=<n> (default 50) random port programs
# Builds each bench once with coverage, runs the suites as parallel shards (each writes its own
# coverage file), merges them and prints per-module percentages for the RTL in src/.
# Output: test/sim_build/coverage/{merged.dat,report.txt,uncovered.txt,annotated/}
# Set NICE=1 to run at lowest priority when the machine is busy.
set -uo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$REPO/scripts/env.sh"
JOBS=${1:-$("$REPO/scripts/jobs.sh" 400)}
[ "${NICE:-0}" = 1 ] && renice -n 19 $$ >/dev/null
OUT="$REPO/test/sim_build/coverage"
rm -rf "$OUT" "$REPO"/test/sim_build/cov_tb*   # fresh builds (make does not track EXTRA_ARGS)
mkdir -p "$OUT/dat" "$OUT/logs"
VL_ARGS="--coverage-line --coverage-toggle --coverage-expr --timing -Wno-fatal -Wno-lint -Wno-style"
# common make arguments per bench (each bench has one shared coverage build)
declare -A BENCH=(
  [core]="TB=tb_core SIM_BUILD=sim_build/cov_tb_core"
  [top]="TB=tb WAVES=0 SIM_BUILD=sim_build/cov_tb"
  [crc]="TB=tb_crc SIM_BUILD=sim_build/cov_tb_crc"
)
mk() { make -s -C "$REPO/test" SIM=verilator EXTRA_ARGS="$VL_ARGS" "$@"; }
export -f mk; export REPO OUT VL_ARGS

echo "Building the coverage benches..."
for b in core top crc; do
  d=${BENCH[$b]##*SIM_BUILD=}
  mk ${BENCH[$b]} "$d/Vtop" >"$OUT/logs/build_$b.log" 2>&1 &
done
wait
for b in core top crc; do
  d=${BENCH[$b]##*SIM_BUILD=}
  [ -x "$REPO/test/$d/Vtop" ] || { echo "build of $b failed: $OUT/logs/build_$b.log"; exit 1; }
done

# name | bench | make arguments
SHARDS="core|core|TESTS=test_core
ports|core|TESTS=test_core_ports
system|top|TESTS=test_system
tt_top|top|TESTS=test
crc|crc|TESTS=test_crc
i2c_fast|top|TESTS=test_i2c COCOTB_TEST_FILTER=test_i2c_fast
i2c_400k|top|TESTS=test_i2c COCOTB_TEST_FILTER=test_i2c_eeprom_400k
proto_spi|top|TESTS=test_protocols COCOTB_TEST_FILTER=test_spi
proto_uart_echo|top|TESTS=test_protocols COCOTB_TEST_FILTER=test_uart_echo
proto_uart_hello|top|TESTS=test_protocols COCOTB_TEST_FILTER=test_uart_hello
proto_uart_tx|top|TESTS=test_protocols COCOTB_TEST_FILTER=test_uart_tx
proto_uart_rx|top|TESTS=test_protocols COCOTB_TEST_FILTER=test_uart_rx"
[ -f "$REPO/test/test_all_four.py" ] && SHARDS+=$'\n'"all_four|top|TESTS=test_all_four"
[ -f "$REPO/test/test_sniff.py" ] && SHARDS+=$'\n'"sniff|top|TESTS=test_sniff"
[ -f "$REPO/test/test_jtag_swd.py" ] && SHARDS+=$'\n'"jtag_swd|top|TESTS=test_jtag_swd"
for t in test_core_illegal test_core_threads test_core_pinmux; do
  [ -f "$REPO/test/$t.py" ] && SHARDS+=$'\n'"${t#test_}|core|TESTS=$t"
done
[ -f "$REPO/test/test_debug_threads.py" ] && SHARDS+=$'\n'"debug_threads|top|TESTS=test_debug_threads"
if [ -s "$REPO/test/selected_port_seeds.txt" ]; then
  SHARDS+=$'\n'"ports_selected|core|TESTS=test_core_ports COCOTB_TEST_FILTER=test_port_random_lockstep PORT_SEEDS=$(grep -v '^#' "$REPO/test/selected_port_seeds.txt" | paste -sd,)"
fi
# random port programs (rgen_ports, test_core_ports): PORT_COUNT seeds (default 50)
PORT_COUNT=${PORT_COUNT:-50}
N=$(( JOBS < PORT_COUNT ? JOBS : PORT_COUNT ))
for ((k = 0; k < N; k++)); do
  a=$(( k * PORT_COUNT / N )); b=$(( (k + 1) * PORT_COUNT / N - 1 ))
  SHARDS+=$'\n'"port_prog_$k|core|TESTS=test_core_ports COCOTB_TEST_FILTER=test_port_random_lockstep PORT_SEEDS=$a-$b"
done
if [ -s "$REPO/test/selected_seeds.txt" ]; then
  SHARDS+=$'\n'"random_selected|core|TESTS=test_core_random RANDOM_SEEDS=$(paste -sd, "$REPO/test/selected_seeds.txt")"
fi
RANDOM_COUNT=${RANDOM_COUNT:-200}
N=$(( JOBS < RANDOM_COUNT ? JOBS : RANDOM_COUNT ))
for ((k = 0; k < N; k++)); do
  a=$(( k * RANDOM_COUNT / N )); b=$(( (k + 1) * RANDOM_COUNT / N - 1 ))
  SHARDS+=$'\n'"random_$k|core|TESTS=test_core_random RANDOM_SEEDS=$a-$b"
done
# random programs with timed-port atoms (RANDOM_PORT_COUNT seeds, default 100)
RANDOM_PORT_COUNT=${RANDOM_PORT_COUNT:-100}
N=$(( JOBS < RANDOM_PORT_COUNT ? JOBS : RANDOM_PORT_COUNT ))
for ((k = 0; k < N; k++)); do
  a=$(( k * RANDOM_PORT_COUNT / N )); b=$(( (k + 1) * RANDOM_PORT_COUNT / N - 1 ))
  SHARDS+=$'\n'"random_port_$k|core|TESTS=test_core_random RANDOM_PORTS=1 RANDOM_SEEDS=$a-$b"
done

run_shard() {
  IFS='|' read -r name bench args <<<"$1"
  local bargs; bargs=$(eval echo "\${BENCH_$bench}")
  if mk $bargs $args RESULTS="$OUT/logs/$name.xml" \
        COCOTB_PLUSARGS="+verilator+coverage+file+$OUT/dat/$name.dat" >"$OUT/logs/$name.log" 2>&1 \
     && ! grep -qE 'FAIL=[1-9]' "$OUT/logs/$name.log" && [ -s "$OUT/dat/$name.dat" ]; then
    echo "PASS  $name"
  else
    echo "FAIL  $name   (log: $OUT/logs/$name.log)"; return 1
  fi
}
export -f run_shard
export BENCH_core="${BENCH[core]}" BENCH_top="${BENCH[top]}" BENCH_crc="${BENCH[crc]}"
echo "$SHARDS" | xargs -P "$JOBS" -I{} bash -c 'run_shard "$@"' _ {}
rc=$?

verilator_coverage --write "$OUT/merged.dat" "$OUT"/dat/*.dat
verilator_coverage --annotate "$OUT/annotated" --annotate-min 1 "$OUT/merged.dat" >/dev/null
python "$REPO/scripts/coverage_report.py" "$OUT/merged.dat" | tee "$OUT/report.txt"
python "$REPO/scripts/coverage_report.py" "$OUT/merged.dat" --uncovered >"$OUT/uncovered.txt"
echo "Unhit points: $OUT/uncovered.txt   annotated sources: $OUT/annotated/"
[ $rc -eq 0 ] || echo "Some shards FAILED (their coverage is still merged)."
exit $rc
