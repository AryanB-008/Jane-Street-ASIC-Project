#!/usr/bin/env bash
# Runs every test suite, in parallel. Usage: scripts/run-tests.sh [JOBS]
# (default: scripts/jobs.sh, i.e. whatever fits in the free cores and RAM right now)
# Set NICE=1 to run at lowest priority when the machine is busy.
# SIM picks the simulator for the cocotb benches (the other suites run once either way):
#   SIM=icarus (default)   SIM=verilator (faster)   SIM=both (every cocotb suite on both; the
#   Verilator copies are named <suite>_vl)
# Under Verilator each bench (TB) is built once, up front, and all its suites share that build.
set -uo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$REPO/scripts/env.sh"
JOBS=${1:-$("$REPO/scripts/jobs.sh" 150)}   # sized to the free cores/RAM right now
[ "${NICE:-0}" = 1 ] && renice -n 19 $$ >/dev/null
LOG="$REPO/test/sim_build/logs"; mkdir -p "$LOG"

# name | command   (one suite per line; cocotb benches each have their own build dir)
SUITES=$(cat <<'S'
model|python -m pytest -q -n 4 model/tests --ignore=model/tests/test_can_iss.py
model_can|python -m pytest -q -n 4 model/tests/test_can_iss.py
tt_top|make -s -C test TB=tb TESTS=test
sram|make -s -C test TB=tb_sram TESTS=test_sram
crc|make -s -C test TB=tb_crc TESTS=test_crc
regfile_latch|test/run_regfile_latch.sh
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
ws2812|make -s -C test TB=tb TESTS=test_ws2812 WAVES=0 SIM_BUILD=sim_build/rtl_ws2812
onewire|make -s -C test TB=tb TESTS=test_onewire WAVES=0 SIM_BUILD=sim_build/rtl_onewire
jtag|make -s -C test TB=tb TESTS=test_jtag_swd WAVES=0 SIM_BUILD=sim_build/rtl_jtag COCOTB_TEST_FILTER=test_jtag_idcode
swd|make -s -C test TB=tb TESTS=test_jtag_swd WAVES=0 SIM_BUILD=sim_build/rtl_swd COCOTB_TEST_FILTER=test_swd
sniff|make -s -C test TB=tb TESTS=test_sniff WAVES=0 SIM_BUILD=sim_build/rtl_sniff
targets_spi|make -s -C test TB=tb TESTS=test_targets WAVES=0 SIM_BUILD=sim_build/rtl_targets_spi COCOTB_TEST_FILTER=test_spi_target
targets_i2c|make -s -C test TB=tb TESTS=test_targets WAVES=0 SIM_BUILD=sim_build/rtl_targets_i2c COCOTB_TEST_FILTER=test_i2c_target
ps2_12k5|make -s -C test TB=tb TESTS=test_ps2 WAVES=0 SIM_BUILD=sim_build/rtl_ps2a COCOTB_TEST_FILTER=test_ps2_keyboard_12k5
ps2_limits|make -s -C test TB=tb TESTS=test_ps2 WAVES=0 SIM_BUILD=sim_build/rtl_ps2b COCOTB_TEST_FILTER=test_ps2_keyboard_limits
usb_desc|make -s -C test TB=tb TESTS=test_usb WAVES=0 SIM_BUILD=sim_build/rtl_usb_desc COCOTB_TEST_FILTER=test_usb_descriptors
usb_config|make -s -C test TB=tb TESTS=test_usb WAVES=0 SIM_BUILD=sim_build/rtl_usb_config COCOTB_TEST_FILTER=test_usb_configuration
usb_typing|make -s -C test TB=tb TESTS=test_usb WAVES=0 SIM_BUILD=sim_build/rtl_usb_typing COCOTB_TEST_FILTER=test_usb_typing
nec_realtime|make -s -C test TB=tb TESTS=test_nec_ir WAVES=0 SIM_BUILD=sim_build/rtl_nec_rt COCOTB_TEST_FILTER=test_nec_realtime
nec_loop_scaled|make -s -C test TB=tb TESTS=test_nec_ir WAVES=0 SIM_BUILD=sim_build/rtl_nec_s COCOTB_TEST_FILTER=test_nec_loopback_scaled
nec_remote|make -s -C test TB=tb TESTS=test_nec_ir WAVES=0 SIM_BUILD=sim_build/rtl_nec_r COCOTB_TEST_FILTER=test_nec_remote_to_chip
dmx512|make -s -C test TB=tb TESTS=test_dmx512 WAVES=0 SIM_BUILD=sim_build/rtl_dmx512
eth10_raw|make -s -C test TB=tb TESTS=test_eth10 WAVES=0 SIM_BUILD=sim_build/rtl_eth10_raw COCOTB_TEST_FILTER=test_eth10_raw
eth10_large|make -s -C test TB=tb TESTS=test_eth10 WAVES=0 SIM_BUILD=sim_build/rtl_eth10_large COCOTB_TEST_FILTER=test_eth10_large
eth10_udp|make -s -C test TB=tb TESTS=test_eth10 WAVES=0 SIM_BUILD=sim_build/rtl_eth10_udp COCOTB_TEST_FILTER=test_eth10_udp
eth10_timing|make -s -C test TB=tb TESTS=test_eth10 WAVES=0 SIM_BUILD=sim_build/rtl_eth10_timing COCOTB_TEST_FILTER=test_eth10_timing
eth10_link|make -s -C test TB=tb TESTS=test_eth10 WAVES=0 SIM_BUILD=sim_build/rtl_eth10_link COCOTB_TEST_FILTER=test_eth10_link
eth10_rx_short|make -s -C test TB=tb TESTS=test_eth10 WAVES=0 SIM_BUILD=sim_build/rtl_eth10_rx_short COCOTB_TEST_FILTER=test_eth10_rx_short
eth10_rx_large|make -s -C test TB=tb TESTS=test_eth10 WAVES=0 SIM_BUILD=sim_build/rtl_eth10_rx_large COCOTB_TEST_FILTER=test_eth10_rx_large
can_types|make -s -C test TB=tb TESTS=test_can WAVES=0 SIM_BUILD=sim_build/rtl_can_types COCOTB_TEST_FILTER=test_can_types
can_stuffing|make -s -C test TB=tb TESTS=test_can WAVES=0 SIM_BUILD=sim_build/rtl_can_stuffing COCOTB_TEST_FILTER=test_can_stuffing
can_mixed|make -s -C test TB=tb TESTS=test_can WAVES=0 SIM_BUILD=sim_build/rtl_can_mixed COCOTB_TEST_FILTER=test_can_mixed
can_arbitration|make -s -C test TB=tb TESTS=test_can WAVES=0 SIM_BUILD=sim_build/rtl_can_arbitration COCOTB_TEST_FILTER=test_can_arbitration
can_rx_errors|make -s -C test TB=tb TESTS=test_can WAVES=0 SIM_BUILD=sim_build/rtl_can_rx_errors COCOTB_TEST_FILTER=test_can_receive_errors
can_tx_errors|make -s -C test TB=tb TESTS=test_can WAVES=0 SIM_BUILD=sim_build/rtl_can_tx_errors COCOTB_TEST_FILTER=test_can_transmit_errors
can_offset|make -s -C test TB=tb TESTS=test_can WAVES=0 SIM_BUILD=sim_build/rtl_can_offset COCOTB_TEST_FILTER=test_can_clock_offset
mtload|python -m pytest -q tools/mtload/tests
fpga_wrapper|make -s -C fpga/sim WAVES=0
fpga_bridge|make -s -C fpga/sim TB=tb_bridge TESTS=test_bridge WAVES=0
fpga_sram_eq|make -s -C fpga/sim TB=tb_sram_eq TESTS=test_sram_eq
fpga_sram|make -s -C fpga/sim TB=tb_sram TESTS=test_sram
fpga_pinfind|make -s -C fpga/sim TB=tb_pinfind TESTS=test_pinfind WAVES=0
arch_test|JOBS=2 ACT_OPTIONAL=1 scripts/arch-test.sh
core_illegal|make -s -C test TB=tb_core TESTS=test_core_illegal SIM_BUILD=sim_build/rtl_core_illegal
core_threads|make -s -C test TB=tb_core TESTS=test_core_threads SIM_BUILD=sim_build/rtl_core_threads
core_pinmux|make -s -C test TB=tb_core TESTS=test_core_pinmux SIM_BUILD=sim_build/rtl_core_pinmux
ports_gaps|make -s -C test TB=tb_core TESTS=test_core_ports_gaps SIM_BUILD=sim_build/rtl_ports_gaps PORT_GAPS_LONG=1
debug_threads|make -s -C test TB=tb TESTS=test_debug_threads WAVES=0 SIM_BUILD=sim_build/rtl_debug_threads
S
)
# Coverage-selected random PORT programs (model/gpu_port_fuzz.py, generator rgen_ports)
# random port programs (rgen_ports), a fixed set besides the coverage-selected seeds below
SUITES+=$'\n'"ports_random|make -s -C test TB=tb_core TESTS=test_core_ports SIM_BUILD=sim_build/ports_rnd COCOTB_TEST_FILTER=test_port_random_lockstep PORT_SEEDS=0-49"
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

# SIM=verilator / both: rewrite (or add) the cocotb suites for Verilator
SIM=${SIM:-icarus}
case "$SIM" in icarus|verilator|both) ;; *) echo "SIM must be icarus, verilator or both"; exit 2;; esac
if [ "$SIM" != icarus ]; then
  ALL=""; VLBUILDS=""
  while IFS= read -r line; do
    name=${line%%|*}; cmd=${line#*|}
    if [[ "$cmd" != make* ]]; then ALL+="$line"$'\n'; continue; fi
    # SIM=both is exported to the environment: pin the Icarus copy to SIM=icarus explicitly
    [ "$SIM" = both ] && ALL+="$line SIM=icarus"$'\n'
    # drop the per-suite SIM_BUILD: under Verilator the Makefiles default to sim_build/vl_<TB>
    vcmd="$(sed -E 's/ SIM_BUILD=[^ ]+//' <<<"$cmd") SIM=verilator"
    suffix=""; [ "$SIM" = both ] && suffix=_vl
    ALL+="$name$suffix|$vcmd"$'\n'
    dir=$(sed -E 's/.* -C ([^ ]+).*/\1/' <<<"$cmd")
    tb=$(grep -oE ' TB=[^ ]+' <<<"$cmd" | cut -d= -f2)
    [ -z "$tb" ] && { [ "$dir" = test ] && tb=tb || tb=tb_fpga; }
    VLBUILDS+="$dir $tb"$'\n'
  done <<<"$SUITES"
  SUITES=${ALL%$'\n'}
  echo "Building the Verilator benches..."
  build_vl() {   # dir tb
    local log="$LOG/build_vl_${1//\//_}_$2.log"
    (cd "$REPO" && make -s -C "$1" SIM=verilator TB="$2" "sim_build/vl_$2/Vtop") >"$log" 2>&1 \
      || { echo "FAIL  Verilator build of $1 TB=$2   (log: ${log#$REPO/})"; return 1; }
  }
  export -f build_vl; export REPO LOG
  if ! sort -u <<<"${VLBUILDS%$'\n'}" | xargs -P "$JOBS" -L1 bash -c 'build_vl "$@"' _; then
    echo "Some suites FAILED."; exit 1
  fi
fi

run_suite() {
  local name=${1%%|*} cmd=${1#*|} t0=$SECONDS
  # parallel cocotb benches must not share test/results.xml
  [[ "$cmd" == make* ]] && cmd="$cmd RESULTS=$LOG/$name.results.xml"
  if (cd "$REPO" && eval "$cmd") >"$LOG/$name.log" 2>&1 \
     && ! grep -qE 'FAIL=[1-9]|[0-9]+ failed' "$LOG/$name.log"; then
    echo "PASS  $name   ($((SECONDS - t0)) s)"
  else
    echo "FAIL  $name   (log: test/sim_build/logs/$name.log)"; return 1
  fi
}
export -f run_suite; export REPO LOG
# Build every C program once up front: suites run in parallel and several (model tests, cocotb
# benches) `make` the same ELF; two writers racing on one file gave a truncated ELF ("Magic
# number does not match") in a 2026-12-16 run.
make -s -C "$REPO/sw" -j"$JOBS" all >"$LOG/sw_build.log" 2>&1 \
  || { echo "FAIL  sw_build   (log: test/sim_build/logs/sw_build.log)"; exit 1; }
echo "$SUITES" | xargs -P "$JOBS" -I{} bash -c 'run_suite "$@"' _ {}
rc=$?
[ $rc -eq 0 ] && echo "All suites passed." || echo "Some suites FAILED."
exit $rc
