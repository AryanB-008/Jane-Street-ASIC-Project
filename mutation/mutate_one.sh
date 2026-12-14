#!/usr/bin/env bash
# Writes the mutated module of this mcy task (input.txt holds one mutation) as Verilog:
#   mutate_one.sh <module> <out.v>
# Only <module> is written; the rest of the design stays the original source files.
set -euo pipefail
MOD=$1; OUT=$2
read -r _ MUT < input.txt
cat > mutate.ys <<YS
read_rtlil $PRJDIR/database/design.il
$MUT
select $MOD
write_verilog -noattr -selected $OUT
YS
yosys -ql mutate.log mutate.ys
# Yosys drops parameters after elaboration; mt_core is instantiated with #(.IAW(10), .DAW(10))
# (its defaults), so give the mutated module those parameters back.
if [ "$MOD" = mt_core ]; then
  sed -i 's/^module mt_core(/module mt_core #(parameter IAW = 10, parameter DAW = 10) (/' "$OUT"
fi
