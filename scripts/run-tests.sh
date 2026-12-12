#!/usr/bin/env bash
# Runs every test suite, in parallel. Usage: scripts/run-tests.sh [JOBS]
# (default: scripts/jobs.sh, i.e. whatever fits in the free cores and RAM right now)
# Set NICE=1 to run at lowest priority when the machine is busy.
set -uo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$REPO/scripts/env.sh"
JOBS=${1:-$("$REPO/scripts/jobs.sh" 150)}   # sized to the free cores/RAM right now
[ "${NICE:-0}" = 1 ] && renice -n 19 $$ >/dev/null
LOG="$REPO/test/sim_build/logs"; mkdir -p "$LOG"

# name | command   (one suite per line; cocotb benches each have their own build dir)
SUITES=$(cat <<'S'
model|python -m pytest -q -n 4 model/tests
tt_top|make -s -C test TB=tb TESTS=test
sram|make -s -C test TB=tb_sram TESTS=test_sram
crc|make -s -C test TB=tb_crc TESTS=test_crc
core|make -s -C test TB=tb_core TESTS=test_core
ports|make -s -C test TB=tb_core TESTS=test_core_ports SIM_BUILD=sim_build/rtl_ports
system|make -s -C test TB=tb TESTS=test_system WAVES=0 SIM_BUILD=sim_build/rtl_system
models|make -s -C test TB=tb_models TESTS=test_models
proto_spi|make -s -C test TB=tb TESTS=test_protocols WAVES=0 SIM_BUILD=sim_build/rtl_proto_spi COCOTB_TEST_FILTER=test_spi
proto_uart_echo|make -s -C test TB=tb TESTS=test_protocols WAVES=0 SIM_BUILD=sim_build/rtl_proto_echo COCOTB_TEST_FILTER=test_uart_echo
proto_uart_hello|make -s -C test TB=tb TESTS=test_protocols WAVES=0 SIM_BUILD=sim_build/rtl_proto_hello COCOTB_TEST_FILTER=test_uart_hello
proto_uart_tx|make -s -C test TB=tb TESTS=test_protocols WAVES=0 SIM_BUILD=sim_build/rtl_proto_tx COCOTB_TEST_FILTER=test_uart_tx
proto_uart_rx|make -s -C test TB=tb TESTS=test_protocols WAVES=0 SIM_BUILD=sim_build/rtl_proto_rx COCOTB_TEST_FILTER=test_uart_rx
i2c_sim|make -s -C test TB=tb TESTS=test_i2c WAVES=0 SIM_BUILD=sim_build/rtl_i2c_sim COCOTB_TEST_FILTER=test_i2c_fast
i2c_400k|make -s -C test TB=tb TESTS=test_i2c WAVES=0 SIM_BUILD=sim_build/rtl_i2c_400k COCOTB_TEST_FILTER=test_i2c_eeprom_400k
i2c_100k|make -s -C test TB=tb TESTS=test_i2c WAVES=0 SIM_BUILD=sim_build/rtl_i2c_100k COCOTB_TEST_FILTER=test_i2c_eeprom_100k
all_four|make -s -C test TB=tb TESTS=test_all_four WAVES=0 SIM_BUILD=sim_build/rtl_all_four
jtag|make -s -C test TB=tb TESTS=test_jtag_swd WAVES=0 SIM_BUILD=sim_build/rtl_jtag COCOTB_TEST_FILTER=test_jtag_idcode
swd|make -s -C test TB=tb TESTS=test_jtag_swd WAVES=0 SIM_BUILD=sim_build/rtl_swd COCOTB_TEST_FILTER=test_swd
sniff|make -s -C test TB=tb TESTS=test_sniff WAVES=0 SIM_BUILD=sim_build/rtl_sniff
ps2_12k5|make -s -C test TB=tb TESTS=test_ps2 WAVES=0 SIM_BUILD=sim_build/rtl_ps2a COCOTB_TEST_FILTER=test_ps2_keyboard_12k5
ps2_limits|make -s -C test TB=tb TESTS=test_ps2 WAVES=0 SIM_BUILD=sim_build/rtl_ps2b COCOTB_TEST_FILTER=test_ps2_keyboard_limits
nec_realtime|make -s -C test TB=tb TESTS=test_nec_ir WAVES=0 SIM_BUILD=sim_build/rtl_nec_rt COCOTB_TEST_FILTER=test_nec_realtime
nec_loop_scaled|make -s -C test TB=tb TESTS=test_nec_ir WAVES=0 SIM_BUILD=sim_build/rtl_nec_s COCOTB_TEST_FILTER=test_nec_loopback_scaled
nec_remote|make -s -C test TB=tb TESTS=test_nec_ir WAVES=0 SIM_BUILD=sim_build/rtl_nec_r COCOTB_TEST_FILTER=test_nec_remote_to_chip
dmx512|make -s -C test TB=tb TESTS=test_dmx512 WAVES=0 SIM_BUILD=sim_build/rtl_dmx512
mtload|python -m pytest -q tools/mtload/tests
fpga_wrapper|make -s -C fpga/sim WAVES=0
fpga_bridge|make -s -C fpga/sim TB=tb_bridge TESTS=test_bridge WAVES=0
fpga_sram_eq|make -s -C fpga/sim TB=tb_sram_eq TESTS=test_sram_eq
fpga_sram|make -s -C fpga/sim TB=tb_sram TESTS=test_sram
arch_test|JOBS=2 ACT_OPTIONAL=1 scripts/arch-test.sh
S
)
# Coverage-selected random PORT programs (model/gpu_port_fuzz.py, generator rgen_ports)
if [ -s "$REPO/test/selected_port_seeds.txt" ]; then
  SUITES+=$'\n'"ports_selected|make -s -C test TB=tb_core TESTS=test_core_ports SIM_BUILD=sim_build/ports_sel COCOTB_TEST_FILTER=test_port_random_lockstep PORT_SEEDS=$(grep -v '^#' "$REPO/test/selected_port_seeds.txt" | paste -sd,)"
fi
# Coverage-selected seeds (model/gpu_fuzz.py picks the few programs that together cover every
# behaviour seen in 100k GPU-simulated programs): cheap, high-value RTL lockstep.
if [ -s "$REPO/test/selected_seeds.txt" ]; then
  SUITES+=$'\n'"random_selected|make -s -C test TB=tb_core TESTS=test_core_random SIM_BUILD=sim_build/rand_sel RANDOM_SEEDS=$(paste -sd, "$REPO/test/selected_seeds.txt")"
fi
# Random lockstep: RANDOM_COUNT seeds (default 200) split into one shard per job slot, each
# with its own build directory so the shards never race.
RANDOM_COUNT=${RANDOM_COUNT:-200}
SHARDS=$(( JOBS < RANDOM_COUNT ? JOBS : RANDOM_COUNT ))
for ((k = 0; k < SHARDS; k++)); do
  a=$(( k * RANDOM_COUNT / SHARDS )); b=$(( (k + 1) * RANDOM_COUNT / SHARDS - 1 ))
  SUITES+=$'\n'"random_$k|make -s -C test TB=tb_core TESTS=test_core_random SIM_BUILD=sim_build/rand_$k RANDOM_SEEDS=$a-$b"
done
# Random lockstep with timed-port atoms (gen_program(seed, ports=True), every pad every cycle):
# RANDOM_PORT_COUNT seeds (default 100), sharded the same way.
RANDOM_PORT_COUNT=${RANDOM_PORT_COUNT:-100}
PSHARDS=$(( JOBS < RANDOM_PORT_COUNT ? JOBS : RANDOM_PORT_COUNT ))
for ((k = 0; k < PSHARDS; k++)); do
  a=$(( k * RANDOM_PORT_COUNT / PSHARDS )); b=$(( (k + 1) * RANDOM_PORT_COUNT / PSHARDS - 1 ))
  SUITES+=$'\n'"random_port_$k|make -s -C test TB=tb_core TESTS=test_core_random SIM_BUILD=sim_build/rand_port_$k RANDOM_PORTS=1 RANDOM_SEEDS=$a-$b"
done

run_suite() {
  local name=${1%%|*} cmd=${1#*|}
  # parallel cocotb benches must not share test/results.xml
  [[ "$cmd" == make* ]] && cmd="$cmd RESULTS=$LOG/$name.results.xml"
  if (cd "$REPO" && eval "$cmd") >"$LOG/$name.log" 2>&1 \
     && ! grep -qE 'FAIL=[1-9]|[0-9]+ failed' "$LOG/$name.log"; then
    echo "PASS  $name"
  else
    echo "FAIL  $name   (log: test/sim_build/logs/$name.log)"; return 1
  fi
}
export -f run_suite; export REPO LOG
echo "$SUITES" | xargs -P "$JOBS" -I{} bash -c 'run_suite "$@"' _ {}
rc=$?
[ $rc -eq 0 ] && echo "All suites passed." || echo "Some suites FAILED."
exit $rc
