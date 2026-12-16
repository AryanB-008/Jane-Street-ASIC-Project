#!/bin/bash
# usage: flow.sh <rundir> <config.json> [librelane args, e.g. --from Magic.StreamOut]
# Local LibreLane run with the Tcl builds of Magic/Netgen (tools/magic-tcl, tools/netgen-tcl).
# Resume: copy a finished run dir, delete the failed step dirs, pass --from <step id>.
set -e
M=/home/aryan/Downloads/jane-street-asic/protocol-emulator
WT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)
source $M/scripts/env.sh >/dev/null 2>&1 || true
T=$M/tools
export PATH="$T/tt-venv/bin:$T/eda/bin:$T/magic-tcl/bin:$T/netgen-tcl/bin:$PATH:$T/klayout-env/bin"
export PDK_ROOT="$T/pdk" PDK=ihp-sg13cmos5l
rd=$1; cfg=$2; shift 2
cd $WT   # librelane_plugin_sram_pdn.py is imported from here
mkdir -p "$rd"
python -m librelane --pdk-root "$PDK_ROOT" --pdk ihp-sg13cmos5l --run-tag "$(basename $rd)" --force-run-dir "$rd" --hide-progress-bar "$@" "$cfg"
