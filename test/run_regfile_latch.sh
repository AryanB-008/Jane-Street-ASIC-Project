#!/usr/bin/env bash
# Latch register file check (test/tb_regfile_latch.v): the cell version of mt_regfile
# USE_LATCH=1 against the flop version, with timed cell models; then the same RTL elaborated
# against the PDK's own sg13cmos5l cell models (pin names and directions must match).
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MAIN="${MT_MAIN:-$(cd "$REPO" && git rev-parse --path-format=absolute --git-common-dir | sed 's#/.git$##')}"
B="$REPO/test/sim_build/regfile_latch"
mkdir -p "$B"
iverilog -g2005 -DSYNTHESIS -o "$B/tb.vvp" "$REPO/test/tb_regfile_latch.v" "$REPO/src/mt_regfile.v"
out=$(vvp -n "$B/tb.vvp" +seed="${SEED:-1}")
echo "$out" | tail -3
echo "$out" | grep -q "^PASS" || exit 1
PDKV="$MAIN/tools/pdk/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/verilog"
iverilog -g2005 -DSYNTHESIS -DPDK_MODELS -o "$B/tb_pdk.vvp" -s tb_regfile_latch \
  "$REPO/test/tb_regfile_latch.v" "$REPO/src/mt_regfile.v" \
  "$PDKV/sg13cmos5l_stdcell.v" "$PDKV/sg13cmos5l_udp.v"
echo "PASS: elaborates against the PDK cell models"
