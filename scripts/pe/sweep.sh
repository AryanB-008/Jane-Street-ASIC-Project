#!/usr/bin/env bash
# Run many scripts/place-estimate.sh configurations in parallel and tabulate them.
#   scripts/pe/sweep.sh <list_file> <out_dir> [jobs]
# List lines (in dependency order; '#' comments):
#   syn <key> [VARIANT=fifo2,ports3,...] [ENV=value ...]   synthesis only -> <out>/syn/<key>
#   run <name> <syn_key> [ENV=value ...]                    full flow on that netlist
#   rt  <name> <run_name> [ENV=value ...]                   timing repair only, from <run_name>'s
#                                                            post-CTS database (UNCERTAINTY,
#                                                            HOLD_MARGIN, CLOCK_PERIOD sweeps)
# VARIANT applies scripts/pe/make_variant.py to a copy of src/ (sizing experiments only).
# Jobs run in list order, so a line may only depend on earlier lines.
# ESTIMATOR=route-estimate.sh runs scripts/route-estimate.sh (placement + global routing).
# Default parallelism: scripts/jobs.sh 1500 (OpenROAD peaks at ~0.6 GB, synthesis ~0.3 GB).
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
LIST=$(realpath "${1:?list file}"); OUT=$(mkdir -p "${2:?out dir}" && cd "$2" && pwd)
JOBS=${3:-$("$REPO/scripts/jobs.sh" 1500)}
mkdir -p "$OUT/syn" "$OUT/run" "$OUT/src"

job() {   # one list line
  set -euo pipefail
  read -r kind name dep rest <<<"${1%%#*}"
  local envs=() variant=""
  case $kind in
    syn) rest="$dep${rest:+ $rest}"; dep="" ;;
  esac
  for kv in $rest; do
    case $kv in VARIANT=*) variant=${kv#VARIANT=} ;; *) envs+=("$kv") ;; esac
  done
  local wait_for="" netlist="" from=""
  case $kind in
    syn)
      if [ -n "$variant" ]; then
        rm -rf "$OUT/src/$name"
        python3 "$REPO/scripts/pe/make_variant.py" "$REPO/src" "$OUT/src/$name" ${variant//,/ }
        envs+=("SRC=$OUT/src/$name")
      fi
      mkdir -p "$OUT/syn/$name"
      printf '%s\n' "${envs[@]}" > "$OUT/syn/$name/env"
      env "${envs[@]}" SYNTH_ONLY=1 "$REPO/scripts/place-estimate.sh" "$OUT/syn/$name" \
        > "$OUT/syn/$name.log" 2>&1 || echo "FAILED syn $name" ;;
    run)
      until [ -f "$OUT/syn/$dep/summary.txt" ] || grep -q FAILED "$OUT/syn/$dep.log" 2>/dev/null; do sleep 10; done
      # synthesis knobs that also matter after synthesis (macros, tie handling)
      local senv; senv=$(grep -oE '^(MACROS|TIE_SINGLETON)=.*' "$OUT/syn/$dep/env" 2>/dev/null | tr '\n' ' ' || true)
      echo "$dep" > "$OUT/run/$name.syn"
      env $senv "${envs[@]}" NETLIST="$OUT/syn/$dep/netlist.nl.v" \
        "$REPO/scripts/${ESTIMATOR:-place-estimate.sh}" "$OUT/run/$name" > "$OUT/run/$name.log" 2>&1 || true ;;
    rt)
      until [ -f "$OUT/run/$dep/summary.txt" ] || [ -f "$OUT/run/$dep.done" ]; do sleep 10; done
      local sk; sk=$(cat "$OUT/run/$dep.syn")
      local senv; senv=$(grep -oE '^(MACROS|TIE_SINGLETON)=.*' "$OUT/syn/$sk/env" 2>/dev/null | tr '\n' ' ' || true)
      echo "$sk" > "$OUT/run/$name.syn"
      env $senv "${envs[@]}" NETLIST="$OUT/syn/$sk/netlist.nl.v" FROM_CTS="$OUT/run/$dep/cts.odb" \
        "$REPO/scripts/${ESTIMATOR:-place-estimate.sh}" "$OUT/run/$name" > "$OUT/run/$name.log" 2>&1 || true ;;
  esac
  [ "$kind" != syn ] && touch "$OUT/run/$name.done"
  echo "done $kind $name"
}
export -f job; export REPO OUT ESTIMATOR
grep -vE '^\s*(#|$)' "$LIST" | tr '\n' '\0' | xargs -0 -P "$JOBS" -I{} bash -c 'job "$1"' _ {}
python3 "$REPO/scripts/pe/table.py" "$OUT" | tee "$OUT/table.md"
