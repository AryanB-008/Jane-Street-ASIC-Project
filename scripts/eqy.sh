#!/usr/bin/env bash
# Formal equivalence check (EQY, from OSS CAD Suite): RTL (src/, files from info.yaml) against a
# synthesized gate-level netlist (Plan 3, Task 5). Independent of simulation: proves the netlist
# computes the same next state and outputs as the RTL, for every input, not only the tested ones.
#   scripts/eqy.sh <netlist.v> [out_dir]      (default out_dir: synth/out/eqy, git-ignored)
# Gold: the RTL, flattened. Gate: the netlist, with the IHP standard cells read as logic from
# their Liberty file (read_liberty gives each cell its function, flops included; the Verilog
# cell models use UDPs that Yosys cannot read). The SRAM macros are black boxes on both sides
# (src/sram_bb.v), so their pins are compared, not their contents.
# EQY matches nets by name (synthesis keeps the register names), cuts the design into small
# partitions at the matched nets, and proves each partition with SAT-based induction.
#   JOBS=<n> parallel partitions (default scripts/jobs.sh 1000), DEPTH=<n> induction depth (2;
#   every matched register is a cut point, so most partitions are combinational).
# Result: the summary and any unproven partitions from <out_dir>/eqy.log (work files and per-partition
# logs in <out_dir>/metronome/strategies/<partition>/sat/).
# Status (2026-12-13, local AREA 2 netlist of main): 877 of 928 partitions proved. The 51
# unproven are cut-point artifacts, not design bugs (gate-level simulation covers this logic):
#  - 40 start_pc: synthesis folded the core's registered MMIO address into START_PC's read port
#    and re-made two unnamed copies of mmio_addr[3:2] (netlist flops _00000_/_00001_, the mux4
#    selects of the spc[wa[1:0]] read). Unnamed, they cannot be matched, so EQY lets their start
#    value differ from the originals; one clock later they are equal. PDR (abc pdr) finds
#    exactly that start-state counterexample.
#  - 4 SRAM A_WEN/A_REN partitions: the RTL net en is gone in the netlist (it computes en & we
#    directly), so the RTL side is cut at a net the netlist does not have.
#  - spi_miso, u_spi.tx, 4x sh_tx, crc_value: a flop that drives an output port; the netlist
#    buffers the port, the RTL does not, so the port cut also cuts the flop on the RTL side.
set -uo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$REPO/scripts/env.sh"
if [ ! -d "$PDK_ROOT" ]; then     # git worktree: tools/ live in the main checkout
  MAIN=$(cd "$REPO" && git rev-parse --path-format=absolute --git-common-dir | sed 's#/.git$##')
  source "$MAIN/scripts/env.sh"; export MT_REPO="$REPO"
fi
NL=$(cd "$(dirname "${1:?usage: eqy.sh <netlist.v> [out_dir]}")" && pwd)/$(basename "$1")
OUT=$(mkdir -p "${2:-$REPO/synth/out/eqy}" && cd "${2:-$REPO/synth/out/eqy}" && pwd)
JOBS=${JOBS:-$("$REPO/scripts/jobs.sh" 1000)}
DEPTH=${DEPTH:-2}
LIB=$PDK_ROOT/$PDK/libs.ref/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_typ_1p20V_25C.lib
SRCS=$(sed -n '/source_files:/,/^[^ ]/p' "$REPO/info.yaml" | grep -o '"[^"]*\.v"' | tr -d '"' \
       | sed "s#^#$REPO/src/#" | tr '\n' ' ')
TOP=tt_um_metronome_protocol_emu

cat > "$OUT/metronome.eqy" <<EOF
[options]
splitnets on

[gold]
read_verilog -sv $SRCS
prep -top $TOP
flatten
memory_map
# synthesis re-encodes the SPI port's fetch_state FSM (one-hot, same register name): do the
# same here so the matched names mean the same bits
fsm
# opt: fold the constant-index reads of register arrays (stat[g], spc[g]) into plain wires, so
# their aliases (status, start_pc: the names the netlist keeps) name the flop outputs
opt

[gate]
read_liberty -ignore_miss_func $LIB
read_verilog -sv $REPO/src/sram_bb.v
read_verilog $NL
prep -top $TOP
flatten
# Match only flop outputs, SRAM outputs and ports: hide every other name on this side (in the
# RTL, all names stay, so a flop is matched under whichever of its aliases the netlist kept).
# Synthesis restructures combinational logic; a cut at a net it no longer has would let that
# net take values its logic never gives (false failures).
# (%a keeps their aliases, e.g. the pin nets that flattening the Liberty cells creates,
# _12345_.CLK: without those, EQY's partitioner trips over the clock.)
rename -hide t:*DFF* %co t:RM_IHPSG13_* %co:+[A_DOUT,B_DOUT] %u x:* %u %a w:* %D
opt_clean

[strategy sat]
use sat
depth $DEPTH
EOF
cd "$OUT"
echo "eqy: $NL vs src/ ($JOBS jobs, depth $DEPTH) -> $OUT/metronome"
eqy -f -j "$JOBS" metronome.eqy > eqy.log 2>&1
rc=$?
tail -5 eqy.log
grep -E "failed|FAIL" eqy.log | head -20
exit $rc
