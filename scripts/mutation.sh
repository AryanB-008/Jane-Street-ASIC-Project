#!/usr/bin/env bash
# Mutation testing with mcy (Plan 2, Task 10): how many deliberately broken designs do the
# lockstep tests catch?
#   scripts/mutation.sh [module ...]       default: mt_core mt_decode mt_alu mt_port mt_pinmux
#   SIZE=<n> mutants per module (default 200), SEED (default 1), JOBS (default scripts/jobs.sh)
#   MUT_RANDOM_SEEDS, MUT_PORT_SEEDS: extra random seeds in the kill suite (mutation/test_sim.sh)
#   KILL_SET=2 (default): kill suites lockstep2/system2, i.e. including the tests written for
#   the gaps the first campaign found; KILL_SET=1: the original suites lockstep/system;
#   KILL_SET=3: lockstep3/system2 (lockstep2 + test_core_ports_gaps, the mt_port corners).
#   MUT_WORK=<dir> work folder (default mutation/work), e.g. to keep both campaigns.
#   UPGRADE_FROM=<work dir of a campaign with a smaller KILL_SET>: re-test only that campaign's
#   survivors with the current suites (its kills stand, because the bigger suites contain the
#   old ones).
#   RESUME=1 keeps existing mcy databases (cached results) and only runs what is missing, e.g.
#   after a test was added to mutation/config.mcy.in
# Each module gets an mcy project in mutation/work/<module>/ (git-ignored) made from
# mutation/config.mcy.in. Per mutant: the cocotb lockstep suite runs with the mutated module
# (killed if any test fails); survivors run the slower full-chip suites; mutants that survive
# both get a formal equivalence proof (mutation/test_eq.sh)
# that separates equivalent mutants from real test gaps. Results:
#   mutation/work/summary.txt              kill rate per module
#   mutation/work/<module>/survivors.txt   every surviving mutant with its source line
# Set NICE=1 to run at lowest priority when the machine is busy.
set -uo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$REPO/scripts/env.sh"
FIXED_JOBS=${JOBS:-}   # empty: re-measured with scripts/jobs.sh before each module

SIZE=${SIZE:-200}
SEED=${SEED:-1}
SEQ=${SEQ:-4}                 # time steps for equiv_simple/equiv_induct (sequential modules)
[ "${NICE:-0}" = 1 ] && renice -n 19 $$ >/dev/null
MUT="$REPO/mutation"
WORK="${MUT_WORK:-$MUT/work}"
mkdir -p "$WORK"

# module | kill suite | sources (module first; the others are its submodules) | eq seq
KILL_SET=${KILL_SET:-2}
case "$KILL_SET" in
  1) LS=lockstep; SYS=system ;;
  3) LS=lockstep3; SYS=system2 ;;
  *) LS=lockstep2; SYS=system2 ;;
esac
TABLE="mt_core|lockstep|mt_core.v mt_regfile.v mt_decode.v mt_alu.v|$SEQ
mt_decode|lockstep|mt_decode.v|1
mt_alu|lockstep|mt_alu.v|1
mt_port|lockstep|mt_port.v mt_crc.v|$SEQ
mt_pinmux|lockstep|mt_pinmux.v|1"
MODS=("$@")
[ ${#MODS[@]} -eq 0 ] && MODS=(mt_core mt_decode mt_alu mt_port mt_pinmux)

# Build the C test programs once, so parallel mutants never race on sw/build.
make -s -C "$REPO/test" TB=tb_core TESTS=test_core SIM_BUILD=sim_build/mut_prebuild \
     RESULTS="$WORK/prebuild.xml" >"$WORK/prebuild.log" 2>&1 \
  || { echo "baseline test_core failed: $WORK/prebuild.log"; exit 1; }

for mod in "${MODS[@]}"; do
  line=$(grep "^$mod|" <<<"$TABLE") || { echo "unknown module $mod"; exit 1; }
  IFS="|" read -r _ suite srcs seq <<<"$line"
  d="$WORK/$mod"
  resume=0
  [ "${RESUME:-0}" = 1 ] && [ -f "$d/database/db.sqlite3" ] && resume=1
  if [ -n "${UPGRADE_FROM:-}" ] && [ -f "$UPGRADE_FROM/$mod/database/db.sqlite3" ]; then
    # The KILL_SET=2 suites contain the KILL_SET=1 suites, so a mutant killed there stays
    # killed: start from that campaign's database and drop only the PASS (survived) results,
    # which mcy then re-runs with the bigger suites. Same mutants (same seed), same eq results.
    rm -rf "$d"; mkdir -p "$d"; cp -r "$UPGRADE_FROM/$mod/database" "$d/"
    python3 "$MUT/survivors.py" --forget-pass "$d"
    resume=1
  fi
  [ $resume = 1 ] || { rm -rf "$d"; mkdir -p "$d"; }
  sources=$(for s in $srcs; do printf '%s ' "$REPO/src/$s"; done)
  sed -e "s|@MODULE@|$mod|g" -e "s|@SUITE@|${suite/lockstep/$LS}|g" -e "s|@SYSSUITE@|$SYS|g" -e "s|@SOURCES@|$sources|" \
      -e "s|@SIZE@|$SIZE|" -e "s|@SEED@|$SEED|" -e "s|@SEQ@|$seq|g" -e "s|@MUTDIR@|$MUT|g" \
      "$MUT/config.mcy.in" > "$d/config.mcy"
  JOBS=${FIXED_JOBS:-$("$REPO/scripts/jobs.sh" 300)}
  echo "== $mod: $SIZE mutants, suites '${suite/lockstep/$LS}' + '$SYS', $JOBS jobs"
  if [ $resume = 1 ]; then
    # keep the cached results, re-apply the (possibly changed) logic, queue the missing tests
    (cd "$d" && mcy reset >reset.log 2>&1) || { echo "mcy reset failed: $d/reset.log"; exit 1; }
  else
    (cd "$d" && mcy init >init.log 2>&1) || { echo "mcy init failed: $d/init.log"; exit 1; }
    # Sanity check: the unmutated module written by Yosys must pass the suites and be
    # equivalent (the full-chip suite once per run; it also builds the C programs it needs).
    mkdir -p "$d/baseline"
    echo "1 select -clear" > "$d/baseline/input.txt"
    (cd "$d/baseline" && PRJDIR="$d" bash "$MUT/test_sim.sh" "$mod" "${suite/lockstep/$LS}" >sim_run.log &&
     cp output.txt sim.txt && PRJDIR="$d" bash "$MUT/test_eq.sh" "$mod" "$seq" >eq_run.log &&
     cp output.txt eq.txt)
    if ! grep -q PASS "$d/baseline/sim.txt" || ! grep -q PASS "$d/baseline/eq.txt"; then
      echo "baseline (no mutation) does not pass: $d/baseline"; exit 1
    fi
  fi
  if [ ! -f "$WORK/system_baseline_ok" ]; then
    mkdir -p "$d/baseline_sys"; echo "1 select -clear" > "$d/baseline_sys/input.txt"
    (cd "$d/baseline_sys" && PRJDIR="$d" bash "$MUT/test_sim.sh" "$mod" "$SYS" >run.log)
    grep -q PASS "$d/baseline_sys/output.txt" \
      || { echo "baseline (no mutation) fails the full-chip suite: $d/baseline_sys"; exit 1; }
    touch "$WORK/system_baseline_ok"
  fi

  start=$(date +%s)
  (cd "$d" && mcy run -j "$JOBS" >run.log 2>&1)
  echo "   $(( $(date +%s) - start )) s"
  (cd "$d" && mcy status 2>/dev/null | sed -n '/mutants/,$p' | sed 's/^/   /')
  python "$MUT/survivors.py" --check "$d" || exit 1
  python "$MUT/survivors.py" "$d" > "$d/survivors.txt"
done

python "$MUT/survivors.py" --summary "$WORK"/mt_* | tee "$WORK/summary.txt"
