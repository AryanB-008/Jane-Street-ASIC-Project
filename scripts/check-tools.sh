#!/usr/bin/env bash
# Prints every tool's version and compiles a tiny C program with the project flags.
# Exits non-zero if anything is missing. Run after `source scripts/env.sh`.
set -u -o pipefail
fail=0
check() { # name, command...
  local name=$1; shift
  if out=$("$@" 2>&1 | head -1); then printf '  %-22s %s\n' "$name" "$out"
  else printf '  %-22s MISSING\n' "$name"; fail=1; fi
}
echo "Tools:"
check riscv-none-elf-gcc riscv-none-elf-gcc --version
check yosys             yosys -V
check sby               sby --help
check eqy               eqy --help
check verilator         verilator --version
iv_check() { # iverilog -V exits non-zero even when fine, so compile an empty module instead
  local d; d=$(mktemp -d); echo 'module t; endmodule' > "$d/t.v"
  iverilog -o "$d/t.vvp" "$d/t.v" && vvp -V | head -1; local rc=$?; rm -rf "$d"; return $rc
}
check "iverilog+vvp"      iv_check
check python            python --version
check cocotb            python -c 'import cocotb; print(cocotb.__version__)'
check pytest            python -m pytest --version
check pyelftools        python -c 'import elftools; print(elftools.__version__)'
check ciel              ciel --version
sigrok_check() { # version, and the protocol decoders the tests rely on
  local v l; v=$(sigrok-cli --version 2>/dev/null | head -1) || return 1
  l=$(sigrok-cli -L 2>/dev/null) || return 1
  for d in uart spi i2c; do
    grep -qE "^  $d " <<<"$l" || { echo "decoder $d missing"; return 1; }
  done
  echo "$v (uart, spi, i2c decoders)"
}
check sigrok-cli        sigrok_check
[ -d "${PDK_ROOT:-/nonexistent}/${PDK:-x}/libs.ref/sg13cmos5l_sram" ] \
  && printf '  %-22s %s\n' PDK "$PDK_ROOT/$PDK" || { printf '  %-22s MISSING\n' PDK; fail=1; }
[ -f "${RISCV_FORMAL:-/nonexistent}/checks/genchecks.py" ] \
  && printf '  %-22s %s\n' riscv-formal "$RISCV_FORMAL" || { printf '  %-22s MISSING\n' riscv-formal; fail=1; }
if python -c 'import torch' 2>/dev/null; then
  printf '  %-22s %s\n' "torch (GPU, optional)" "$(python -c 'import torch;print(torch.__version__, "cuda" if torch.cuda.is_available() else "cpu-only")')"
else printf '  %-22s not installed (optional)\n' torch; fi

echo "Compile test (rv32e/ilp32e):"
tmp=$(mktemp -d)
echo 'int main(void){return 0;}' > "$tmp/t.c"
if riscv-none-elf-gcc -march=rv32e_zicsr -mabi=ilp32e -Os -ffreestanding -nostdlib -nostartfiles \
     -Wl,-e,main "$tmp/t.c" -lgcc -o "$tmp/t.elf" 2>"$tmp/err"; then echo "  ok"
else echo "  FAILED:"; sed 's/^/    /' "$tmp/err"; fail=1; fi
rm -rf "$tmp"
[ $fail -eq 0 ] && echo "All tools OK." || echo "Some tools are missing (run scripts/setup-tools.sh)."
exit $fail
