#!/usr/bin/env bash
# Local Tiny Tapeout hardening (LibreLane, no Docker, no sudo) - the same steps as the
# tt-gds-action, using the tools under tools/:
#   OpenROAD/OpenSTA (LibreLane 3.1's pinned build: see the preflight below), Magic 8.3.712 + Netgen 1.5.336 (built from source
#   WITH Tcl into tools/magic-tcl, tools/netgen-tcl; the older tools/magic + tools/netgen are
#   non-Tcl builds that LibreLane cannot drive: "magic: Unknown option '-noconsole'"), KLayout (tools/klayout-env), LibreLane 3.1.0rc1 and
#   tt-support-tools deps (tools/tt-venv), Yosys/Verilator (OSS CAD Suite), IHP PDK via ciel.
# Output: runs/wokwi/ (git-ignored). Log: runs/harden.log
# Works in the main checkout or a git worktree (tools/ is always the main checkout's).
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# tools/ lives in the main checkout only (git worktrees share it)
MAIN="${MT_MAIN:-$(cd "$REPO" && git rev-parse --path-format=absolute --git-common-dir | sed 's#/.git$##')}"
source "$MAIN/scripts/env.sh"
T="$MAIN/tools"
for need in "$T/tt-venv/bin/python" "$T/eda/bin/openroad" "$T/magic-tcl/bin/magic" \
            "$T/netgen-tcl/bin/netgen" "$T/klayout-env/bin/klayout" "$T/tt-support-tools/tt_tool.py"; do
  [ -e "$need" ] || { echo "missing $need (see docs/STATUS.md: local hardening tools)"; exit 1; }
done
export PATH="$T/tt-venv/bin:$T/eda/bin:$T/magic-tcl/bin:$T/netgen-tcl/bin:$PATH:$T/klayout-env/bin"
export PDK_ROOT="$T/pdk" PDK=ihp-sg13cmos5l

# Preflight: LibreLane 3.1.0rc1 needs the OpenROAD/OpenSTA it pins (pip extra "tools":
# lln-openroad==26.4.*; CI runs the same build inside ghcr.io/librelane/librelane:3.1.0rc1).
# tools/eda holds a 2022 OpenROAD (f12e2f4, OpenSTA 2.3.1). It lacks the OpenSTA "scenes" API
# (STAPrePNR: invalid command name "sta::scenes"), report_checks -group_path_count,
# insert_tiecells (Floorplan), cut_rows, write_timing_model, report_parasitic_annotation, ...
# so the flow cannot get past step 12 with it. Fail fast here instead of after synthesis.
chk=$(mktemp); trap 'rm -f "$chk"' EXIT
# OpenROAD must have the layout + timing commands; standalone sta only the timing ones
echo 'foreach c {sta::scenes insert_tiecells cut_rows} { if {[llength [info commands $c]] == 0} { puts "MISSING openroad:$c" } }' > "$chk"
echo 'foreach c {sta::scenes} { if {[llength [info commands $c]] == 0} { puts "MISSING sta:$c" } }' > "$chk.sta"
bad=$( { openroad -no_splash -exit "$chk"; sta -no_splash -exit "$chk.sta"; } 2>&1 | grep MISSING | sort -u | tr '\n' ' ' || true)
rm -f "$chk.sta"
if [ -n "$bad" ]; then
  echo "harden-local: openroad=$(command -v openroad) / sta=$(command -v sta) too old for LibreLane 3.1: $bad"
  echo "Fix (needs network, so owner approval): $T/tt-venv/bin/pip install 'lln-openroad==26.4.*'"
  echo "(LibreLane's pinned OpenROAD/OpenSTA; tools/tt-venv/bin is first on PATH here)."
  exit 3
fi
cd "$REPO"
mkdir -p runs
ln -sfn "$T/tt-support-tools" "$REPO/tt"   # tt_tool expects itself at ./tt, as in CI
TT="python ./tt/tt_tool.py"
{
  $TT --create-user-config --pdk ihp-sg13cmos5l
  $TT --harden --no-docker --pdk ihp-sg13cmos5l
  $TT --print-warnings --pdk ihp-sg13cmos5l || true
  $TT --print-stats --pdk ihp-sg13cmos5l || true
} 2>&1 | tee runs/harden.log
