# Source this file: `source scripts/env.sh`. Puts the local tools (under tools/) on PATH.
_MT_REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export MT_REPO="$_MT_REPO"
export MT_TOOLS="$_MT_REPO/tools"
# Order: venv (its python/cocotb win), tools/bin (cocotb-safe vvp), RISC-V GCC, OSS CAD Suite.
export PATH="$MT_TOOLS/venv/bin:$MT_TOOLS/bin:$MT_TOOLS/riscv-gcc/bin:$MT_TOOLS/oss-cad-suite/bin:$PATH"
export VIRTUAL_ENV="$MT_TOOLS/venv"
export PDK_ROOT="$MT_TOOLS/pdk"
export PDK=ihp-sg13cmos5l
export RISCV_FORMAL="$MT_TOOLS/riscv-formal"
unset _MT_REPO
