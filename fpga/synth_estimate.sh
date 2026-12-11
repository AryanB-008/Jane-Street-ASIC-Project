#!/usr/bin/env bash
# Rough FPGA resource estimate with Yosys synth_xilinx (no Vivado needed). Vivado's own
# numbers (fpga/build.tcl -> fpga/out/utilization.rpt) are the real ones; Yosys maps a bit
# differently, but the order of magnitude and the block RAM count are reliable.
#   fpga/synth_estimate.sh [CLK_MHZ]      (source scripts/env.sh first)
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$REPO/fpga/out"; mkdir -p "$OUT"
MHZ=${1:-60}
CHIP="project.v mt_top.v mt_spi_dbg.v mt_core.v mt_decode.v mt_alu.v mt_regfile.v mt_mmio.v
      mt_crc.v mt_periph.v mt_ports.v mt_port.v mt_pinmux.v"
SRCS=""
for f in $CHIP; do SRCS="$SRCS $REPO/src/$f"; done
for f in mt_sram.v mt_uart.v mt_fifo.v mt_uart_spi_bridge.v mt_clkgen.v mt_fpga_top.v; do
  SRCS="$SRCS $REPO/fpga/$f"
done
yosys -q -l "$OUT/yosys_estimate.log" -p "
  read_verilog -sv $SRCS
  chparam -set CLK_MHZ $MHZ mt_fpga_top
  synth_xilinx -family xc7 -top mt_fpga_top -flatten
  tee -o $OUT/yosys_estimate.txt stat
"
# XC7S50 capacity (DS180): 32,600 LUTs, 65,200 flip-flops, 75 RAMB36 (150 RAMB18),
# 120 DSP48E1, 5 MMCM, 210 user I/O in CSGA324.
python3 - "$OUT/yosys_estimate.txt" <<'PY'
import re, sys
t = open(sys.argv[1]).read()
def count(pat):
    return sum(int(n) for n, c in re.findall(r"^\s*(\d+)\s+(\S+)\s*$", t, re.M) if re.fullmatch(pat, c))
# LUTRAM: a RAM64M/RAM32M uses 4 LUTs
luts =count(r"LUT[1-6]") + 4 * count(r"RAM64M|RAM32M") + count(r"RAM(32|64|128|256)X1[SD]")
ffs = count(r"FD(RE|SE|CE|PE|R|S|C|P)?")
b36, b18 = count(r"RAMB36E1"), count(r"RAMB18E1")
dsp = count(r"DSP48E1")
cap = dict(luts=32600, ffs=65200, bram36=75, dsp=120)
rows = [("LUTs (logic + LUTRAM)", luts, cap["luts"]), ("Flip-flops", ffs, cap["ffs"]),
        ("Block RAM (RAMB36 equiv.)", b36 + b18 / 2, cap["bram36"]), ("DSP48E1", dsp, cap["dsp"])]
print(f"{'resource':28s}{'used':>10s}{'XC7S50':>10s}{'%':>7s}")
for name, used, c in rows:
    print(f"{name:28s}{used:>10g}{c:>10d}{100 * used / c:>6.1f}%")
PY
