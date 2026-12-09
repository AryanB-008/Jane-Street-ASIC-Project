#!/usr/bin/env bash
# Generate and run the riscv-formal checks for mt_core.
#   formal/core_rvfi/run.sh [JOBS]   (default 8 checks at once; with the portfolio each check
#                                     runs 3 solvers of a few hundred MB each)
# riscv-formal wants cores/<name>/ inside its own tree, so we make tools/riscv-formal/cores/
# metronome/ holding links to the wrapper and config kept here. Results land in
# tools/riscv-formal/cores/metronome/checks/ (outside git).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
source "$REPO/scripts/env.sh"
# each check runs 3 solvers (portfolio), ~1.5 GB and 3 cores in all
JOBS=${1:-$(( $("$REPO/scripts/jobs.sh" 1500 1000 3) ))}
echo "riscv-formal: $JOBS checks at a time"
CORE="$RISCV_FORMAL/cores/metronome"
[ -L "$CORE" ] && rm "$CORE"
mkdir -p "$CORE"
ln -sf "$HERE/wrapper.sv" "$CORE/wrapper.sv"
ln -sf "$HERE/checks.cfg" "$CORE/checks.cfg"
cd "$CORE"
rm -rf checks
python3 "$RISCV_FORMAL/checks/genchecks.py"
# Solver portfolio: each check races boolector, bitwuzla and yices; the first answer wins.
# Most checks finish in seconds either way; this shortens the long tail (pc_fwd, reg, ...).
# PORTFOLIO=0 keeps the single default solver.
if [ "${PORTFOLIO:-1}" = 1 ]; then
  sed -i 's/^smtbmc boolector$/smtbmc boolector\nsmtbmc bitwuzla\nsmtbmc yices/' checks/*.sby
fi
make -C checks -j"$JOBS" -k
