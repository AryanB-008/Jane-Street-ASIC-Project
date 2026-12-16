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
# Status: synthesized netlist (2026-12-15, AREA 2 of main): all 927 partitions proved, 4.5 min
# with JOBS=3 (the plain name-matching flow: 877 of 928, 51 not). Final post-layout netlist
# (2026-12-16, runs/final_local.nl.v = the run's final/nl/*.nl.v): all 927
# partitions proved, 6.5 min with JOBS=8 (18 register copies found and proved there too).
# Post-layout netlists work as is: fill/decap/tap/antenna/diode cells have no logic function in
# the Liberty file (no outputs), so they vanish when the cells are flattened; clock-tree buffers,
# inserted buffers and hold delay cells (dlygate) are identities by their Liberty functions; the
# copy search below ignores drive strength (resized cells) and cell names (a copy the resizer
# merged is simply not found), and OpenROAD's net names (net123) count as unnamed.
# Three causes of those 51, each fixed soundly, without excluding any partition:
#  - Register copies (40 start_pc, 4 sh_tx, and "crc_value": a large partition that also holds the
#    register file, whose write data includes RX FIFO reads): synthesis (memory_dff) re-made the
#    registers that drive a register-array read address (mmio_addr[3:2], each port's tx_rd/rx_rd)
#    as 18 unnamed flops (_00000_.._00017_) with the original's inputs. EQY cannot match them, so
#    their start value was free. scripts/eqy_copies.py finds each copy, a sat proof here shows
#    that its inputs equal the original's for every state (so they are equal from the first clock
#    edge on, and the chip holds rst_n low for many), and EQY checks the netlist with each copy
#    replaced by its original.
#  - Output port aliases (spi_miso, u_spi.tx): the netlist keeps a flop's name and the port's name
#    for one net, and EQY ordered them differently on the two sides; the gate side now
#    hides the non-port name (the port is still compared).
#  - SRAM enables (A_WEN/A_REN of IMEM and DMEM): every macro pin is compared, so its net is a
#    cut, but the netlist derives A_WEN/A_REN from the logic behind en and A_WEN; [partition] amend gives
#    those partitions that logic (scripts/eqy_srampins.py names the nets on both sides).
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

# Unnamed register copies made by synthesis (scripts/eqy_copies.py): find them, prove that each
# loads exactly what its named original loads (sat on the logic alone: every flop and SRAM is
# removed, so their outputs are free inputs), and give EQY the netlist with each copy replaced by
# its original (merged.v).
yosys -q -p "read_liberty -lib $LIB; read_verilog -sv $REPO/src/sram_bb.v; read_verilog $NL; \
  hierarchy -top $TOP; write_json $OUT/gate_raw.json" || exit 1
python3 -I "$REPO/scripts/eqy_copies.py" "$OUT/gate_raw.json" "$LIB" "$NL" "$OUT/copies_proof.v" \
  "$OUT/merged.v" > "$OUT/copies_proof.cmd" || exit 1
rm -f "$OUT/gate_raw.json"
if [ -s "$OUT/copies_proof.cmd" ]; then
  yosys -l "$OUT/copies_proof.log" -q -p "read_liberty -ignore_miss_func $LIB; \
    read_verilog -sv $REPO/src/sram_bb.v; read_verilog $OUT/copies_proof.v; \
    hierarchy -top $TOP; flatten; delete t:\$_*DFF* t:\$_*LATCH* t:RM_IHPSG13_*; \
    setundef -undriven -expose; $(cat "$OUT/copies_proof.cmd")" > /dev/null \
    || { echo "eqy: register copies NOT proved equal (see $OUT/copies_proof.log)"; exit 1; }
  echo "eqy: $(grep -o "_D_u " "$OUT/copies_proof.cmd" | wc -l) register copies proved equal to their originals (sat)"
fi
GATE_NL=$OUT/merged.v

# Names for the nets on the SRAM write/read enable pins, the same on both sides (see
# scripts/eqy_srampins.py), so the amend rule below can name them.
yosys -q -p "read_verilog -sv $SRCS; prep -top $TOP; flatten; select t:RM_IHPSG13_* %ci1; \
  write_json -selected $OUT/gold_sram.json" || exit 1
yosys -q -p "read_liberty -lib $LIB; read_verilog -sv $REPO/src/sram_bb.v; read_verilog $GATE_NL; \
  hierarchy -top $TOP; select t:RM_IHPSG13_* %ci1; write_json -selected $OUT/gate_sram.json" || exit 1
GOLD_SRAM_NAMES=$(python3 -I "$REPO/scripts/eqy_srampins.py" "$OUT/gold_sram.json" A_WEN,A_REN) || exit 1
GATE_SRAM_NAMES=$(python3 -I "$REPO/scripts/eqy_srampins.py" "$OUT/gate_sram.json" A_WEN,A_REN) || exit 1
rm -f "$OUT/gold_sram.json" "$OUT/gate_sram.json"

cat > "$OUT/metronome.eqy" <<EOF
[options]
splitnets on

[gold]
read_verilog -sv $SRCS
prep -top $TOP
flatten
$GOLD_SRAM_NAMES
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
read_verilog $GATE_NL
prep -top $TOP
$GATE_SRAM_NAMES
flatten
# Match only flop outputs, SRAM outputs and ports: hide every other name on this side (in the
# RTL, all names stay, so a flop is matched under whichever of its aliases the netlist kept).
# Synthesis restructures combinational logic; a cut at a net it no longer has would let that
# net take values its logic never gives (false failures).
# (%a keeps their aliases, e.g. the pin nets that flattening the Liberty cells creates,
# _12345_.CLK: without those, EQY's partitioner trips over the clock.)
# The SRAM enable nets (A_MEN: the RTL net en; A_WEN, A_REN: named above) stay named too, for
# the amend rules below.
rename -hide t:*DFF* %co t:RM_IHPSG13_* %co:+[A_DOUT,B_DOUT] %u t:RM_IHPSG13_* %ci1:+[A_MEN,A_WEN,A_REN] %u x:* %u %a w:* %D
# A flop that drives an output port through a buffer (spi_miso -> uo_out[7]) keeps both names
# here, and after flattening they name the same net, as in the RTL. EQY's partitioner orders the
# aliases differently on the two sides (gold: uo_out[7] before spi_miso, gate: after), so the
# port's partition saw the flop on one side and a cut on the other. The port is matched anyway:
# hide its other (non-port) names here; cell pin names (_123_.X) stay for the clock reason above.
rename -hide o:* %a o:* %d w:_* %d
# The named SRAM enable nets: hide their cell pin aliases (_123_.Y), which EQY would otherwise
# order after the name and match to the macro pin as a second gate net.
rename -hide w:u_top.*.A_WEN w:u_top.*.A_REN %u %a w:u_top.*.A_WEN w:u_top.*.A_REN %u %d
opt_clean

[partition *]
# The SRAM enables. Every macro input pin is compared, so its net is a cut point. The netlist
# computes A_WEN and A_REN from the logic behind the other enable nets: A_WEN uses "an SPI
# access to this memory implies en", A_REN = ~(~en | A_WEN) (= the RTL's en & ~we). With those
# nets cut free, "en=0, A_WEN=1" or "A_WEN=0 while writing" become possible and the partitions
# fail. amend: partitions that read en or A_WEN also get the logic that drives it (both sides).
amend u_top.u_*mem.en
amend u_top.u_*mem.*.A_WEN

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
