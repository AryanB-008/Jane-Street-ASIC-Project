#!/usr/bin/env bash
# For a surviving mutant of a COMBINATIONAL module (mt_pinmux, mt_decode, mt_alu): ask the SAT
# solver for an input that makes the mutant's outputs differ from the original. That input is
# the test the suite is missing.
#   mutation/cex.sh <module> <mutation id>        (after scripts/mutation.sh <module>)
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$REPO/scripts/env.sh"
MOD=$1; ID=$2
D="$REPO/mutation/work/$MOD"
MUT=$(python3 -c "import sqlite3,sys; print(sqlite3.connect(sys.argv[1]).execute(
  'SELECT mutation FROM mutations WHERE mutation_id=?', (int(sys.argv[2]),)).fetchone()[0])" \
  "$D/database/db.sqlite3" "$ID")
T=$(mktemp -d)
cat > "$T/cex.ys" <<YS
read_rtlil $D/database/design.il
$MUT
hierarchy -top $MOD; proc; flatten; opt_clean; rename $MOD uut
design -stash mut
read_rtlil $D/database/design.il
hierarchy -top $MOD; proc; flatten; opt_clean; rename $MOD ref
design -copy-from mut uut
miter -equiv -flatten -make_outputs ref uut miter
hierarchy -top miter
sat -show-inputs -show-outputs -set trigger 1 miter
YS
yosys -q -l "$T/cex.log" "$T/cex.ys" >/dev/null 2>&1 || true
echo "mutant #$ID: $MUT" | sed "s|$REPO/src/||g"
sed -n '/Signal Name/,/^$/p' "$T/cex.log" | grep -v -- '----' | awk '{print $1, $NF}' > "$T/vals"
python3 - "$T/vals" "$MOD" <<'PY'
import sys
vals = {}
for line in open(sys.argv[1]):
    p = line.split()
    if len(p) == 2 and p[0].startswith("\\"):
        vals[p[0][1:]] = p[1]
for k, v in sorted(vals.items()):
    if k.startswith("in_"):
        print(f"  {k[3:]:12s} {v}")
for k, v in sorted(vals.items()):
    if k.startswith("gold_"):
        g = vals.get("gate_" + k[5:])
        if g != v:
            print(f"  output {k[5:]}: original {v}  mutant {g}")
if sys.argv[2] == "mt_pinmux" and "in_cfg" in vals:
    cfg = int(vals["in_cfg"], 2)
    for p in range(4):
        c = (cfg >> (32 * p)) & 0xFFFFFFFF
        print(f"  port{p}: en={c >> 31 & 1} out_pin={c & 31} clk_pin={c >> 10 & 31} "
              f"clk_en={c >> 17 & 1} od={c >> 20 & 1}")
PY
rm -rf "$T"
