#!/usr/bin/env bash
# mcy "eq" test (run only for mutants the simulation did not kill): can the mutant be PROVED
# equivalent to the original?
#   test_eq.sh <module> <seq>
# Yosys equivalence checking (equiv_make / equiv_simple / equiv_induct) of original vs mutant,
# submodules flattened, memories mapped to flops. Signals are matched by name; equiv_induct
# proves the matched pairs equal in every reachable-by-induction state, which is an unbounded
# proof (no depth limit). <seq> is the number of time steps equiv_simple/equiv_induct look back.
# output.txt: PASS    = proved equivalent: the mutant cannot change behaviour (not a test gap)
#             FAIL    = not proved: a likely test gap (or an equivalence that needs an
#                       invariant induction cannot see: judge by hand from survivors.txt)
#             UNKNOWN = timeout or tool error
# (A bounded miter + SymbiYosys check was tried first: on mt_core it timed out after 300 s even
# for the unmutated design, because the two copies' flops cannot be merged structurally.)
exec 2>&1
set -u
MOD=$1; SEQ=$2
[ "$SEQ" -gt 0 ] || SEQ=1
read -r _ MUT < input.txt
# Only ports and flop outputs keep their names, so equiv_make pairs exactly those: a mutation
# that changes an internal combinational wire but no flop and no output is then provable.
# (A mutant whose effect stays inside flops that never reach an output is reported "not
# proved", which is conservative.)
prep_mod() {
  echo "hierarchy -top $MOD; proc; flatten; memory -nomap; memory_map; opt_clean"
  echo "select -set keep x:* t:\$*dff* %co:+[Q] w:* %i %u; rename -hide w:* @keep %d"
  echo "select -clear; opt_clean; rename $MOD $1"
}
cat > eq.ys <<YS
read_rtlil $PRJDIR/database/design.il
$MUT
$(prep_mod uut)
design -stash mut
read_rtlil $PRJDIR/database/design.il
$(prep_mod ref)
design -copy-from mut uut
equiv_make ref uut equiv
hierarchy -top equiv
equiv_simple -seq $SEQ
equiv_induct -seq $SEQ
equiv_status -assert
YS
timeout "${MUT_EQ_TIMEOUT:-300}" yosys -ql eq.log eq.ys
rc=$?
if [ $rc -eq 0 ]; then res=PASS
elif grep -q "unproven" eq.log; then res=FAIL
else res=UNKNOWN; fi
echo "1 $res" > output.txt
exit 0
