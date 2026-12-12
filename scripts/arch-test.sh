#!/usr/bin/env bash
# RISC-V architectural tests (riscv-arch-test, ACT4) on the ISS and the RTL core.
#   scripts/arch-test.sh [run_act.py options]   e.g. --only add,jal  or  --targets iss
# Needs the suite in tools/riscv-arch-test (see verif/arch-test/README.md) and
# qemu-system-riscv32 (the reference model). With ACT_OPTIONAL=1 (scripts/run-tests.sh) a
# missing suite or QEMU is reported as SKIP instead of failing.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$REPO/scripts/env.sh"
ACT_DIR=${ACT_DIR:-$MT_TOOLS/riscv-arch-test}
export ACT_DIR
if [ ! -d "$ACT_DIR/tests/rv32e" ] || ! command -v qemu-system-riscv32 >/dev/null; then
  echo "riscv-arch-test ($ACT_DIR) or qemu-system-riscv32 missing; see verif/arch-test/README.md"
  if [ "${ACT_OPTIONAL:-0}" = 1 ]; then echo "SKIP arch_test"; exit 0; fi
  exit 1
fi
JOBS=${JOBS:-$("$REPO/scripts/jobs.sh" 300)}
exec python "$REPO/verif/arch-test/run_act.py" -j "$JOBS" "$@"
