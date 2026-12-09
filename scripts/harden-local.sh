#!/usr/bin/env bash
# Local Tiny Tapeout hardening (LibreLane, no Docker, no sudo) - the same steps as the
# tt-gds-action, using the tools under tools/:
#   OpenROAD/OpenSTA (tools/eda, micromamba), Magic 8.3.712 + Netgen 1.5.336 (built from source
#   into tools/magic, tools/netgen), KLayout (tools/klayout-env), LibreLane 3.1.0rc1 and
#   tt-support-tools deps (tools/tt-venv), Yosys/Verilator (OSS CAD Suite), IHP PDK via ciel.
# Output: runs/wokwi/ (git-ignored). Log: runs/harden.log
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$REPO/scripts/env.sh"
T="$MT_TOOLS"
for need in "$T/tt-venv/bin/python" "$T/eda/bin/openroad" "$T/magic/bin/magic" \
            "$T/netgen/bin/netgen" "$T/klayout-env/bin/klayout" "$T/tt-support-tools/tt_tool.py"; do
  [ -e "$need" ] || { echo "missing $need (see docs/STATUS.md: local hardening tools)"; exit 1; }
done
export PATH="$T/tt-venv/bin:$T/eda/bin:$T/magic/bin:$T/netgen/bin:$PATH:$T/klayout-env/bin"
export PDK_ROOT="$T/pdk" PDK=ihp-sg13cmos5l
cd "$REPO"
mkdir -p runs
ln -sfn tools/tt-support-tools "$REPO/tt"   # tt_tool expects itself at ./tt, as in CI
TT="python ./tt/tt_tool.py"
{
  $TT --create-user-config --pdk ihp-sg13cmos5l
  $TT --harden --no-docker --pdk ihp-sg13cmos5l
  $TT --print-warnings --pdk ihp-sg13cmos5l || true
  $TT --print-stats --pdk ihp-sg13cmos5l || true
} 2>&1 | tee runs/harden.log
