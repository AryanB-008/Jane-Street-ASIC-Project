## Pin assignments for mt_fpga_top on the Real Digital Boolean Board (XC7S50-1CSGA324).
##
## Checked 2026-12-14 against Real Digital's official Boolean Board constraints file
## ("Boolean constraints file" on https://www.realdigital.org/hardware/boolean ->
##  https://www.realdigital.org/downloads/8d5c167add28c014173edcf51db78bb9.txt,
##  SHA-256 4ad1c2f9a5f08219b03914ae65b44e4f0382c0aa8c0f35bd4a0513b8e1c2a6d3; local copy in
##  tools/boolean-board/Boolean.xdc, git-ignored). Result per line in the ";#" comments:
##   OK     clock, BTN0, SW0-3, LD0-15, UART (all LVCMOS33 in the official file too).
##   Pmod   NOT VERIFIABLE from that file: it has no Pmod section at all. Of our 16 earlier
##          guesses, 11 are in fact 7-segment display pins and 5 (D4 D3 A1 B6 C6) are not even
##          package pins of the CSGA324, so all Pmod PACKAGE_PINs are removed (TODO below);
##          only their IOSTANDARD stays. The Pmod pins must come from the Boolean reference manual or schematic
##          (Pmod+ connectors; note the BASE Boolean board ships WITHOUT them, only the
##          "Upgrade" version has them).
##   Still to check on the manual: UART direction (official names UART_rxd/UART_txd are taken
##          to be from the FPGA side, as ours), BTN0 polarity (pressed = 1 assumed).
## build.tcl refuses to write a bitstream while the PINS_NOT_VERIFIED line below is present
## (`-tclargs 60 check` still runs synthesis/implementation/timing). Delete it only after the
## Pmod pins are replaced with verified ones.
## PINS_NOT_VERIFIED

## ---------------------------------------------------------------- 100 MHz oscillator
set_property -dict {PACKAGE_PIN F14 IOSTANDARD LVCMOS33} [get_ports clk100]   ;# OK: official XDC F14 = clk

## ---------------------------------------------------------------- buttons, switches
## BTN0 = chip reset (active high: pressed = 1). VERIFY polarity too.
set_property -dict {PACKAGE_PIN J2 IOSTANDARD LVCMOS33} [get_ports btn_rst]   ;# OK: official XDC J2 = btn[0]
## SW0..SW3 -> ui_in[4..7] (GPIO 16..19)
set_property -dict {PACKAGE_PIN V2 IOSTANDARD LVCMOS33} [get_ports {sw[0]}]   ;# OK: official XDC V2 = sw[0]
set_property -dict {PACKAGE_PIN U2 IOSTANDARD LVCMOS33} [get_ports {sw[1]}]   ;# OK: official XDC U2 = sw[1]
set_property -dict {PACKAGE_PIN U1 IOSTANDARD LVCMOS33} [get_ports {sw[2]}]   ;# OK: official XDC U1 = sw[2]
set_property -dict {PACKAGE_PIN T2 IOSTANDARD LVCMOS33} [get_ports {sw[3]}]   ;# OK: official XDC T2 = sw[3]

## ---------------------------------------------------------------- LEDs LD0..LD15
set_property -dict {PACKAGE_PIN G1 IOSTANDARD LVCMOS33} [get_ports {led[0]}]    ;# OK: official XDC G1 = led[0]
set_property -dict {PACKAGE_PIN G2 IOSTANDARD LVCMOS33} [get_ports {led[1]}]    ;# OK: official XDC G2 = led[1]
set_property -dict {PACKAGE_PIN F1 IOSTANDARD LVCMOS33} [get_ports {led[2]}]    ;# OK: official XDC F1 = led[2]
set_property -dict {PACKAGE_PIN F2 IOSTANDARD LVCMOS33} [get_ports {led[3]}]    ;# OK: official XDC F2 = led[3]
set_property -dict {PACKAGE_PIN E1 IOSTANDARD LVCMOS33} [get_ports {led[4]}]    ;# OK: official XDC E1 = led[4]
set_property -dict {PACKAGE_PIN E2 IOSTANDARD LVCMOS33} [get_ports {led[5]}]    ;# OK: official XDC E2 = led[5]
set_property -dict {PACKAGE_PIN E3 IOSTANDARD LVCMOS33} [get_ports {led[6]}]    ;# OK: official XDC E3 = led[6]
set_property -dict {PACKAGE_PIN E5 IOSTANDARD LVCMOS33} [get_ports {led[7]}]    ;# OK: official XDC E5 = led[7]
set_property -dict {PACKAGE_PIN E6 IOSTANDARD LVCMOS33} [get_ports {led[8]}]    ;# OK: official XDC E6 = led[8]
set_property -dict {PACKAGE_PIN C3 IOSTANDARD LVCMOS33} [get_ports {led[9]}]    ;# OK: official XDC C3 = led[9]
set_property -dict {PACKAGE_PIN B2 IOSTANDARD LVCMOS33} [get_ports {led[10]}]   ;# OK: official XDC B2 = led[10]
set_property -dict {PACKAGE_PIN A2 IOSTANDARD LVCMOS33} [get_ports {led[11]}]   ;# OK: official XDC A2 = led[11]
set_property -dict {PACKAGE_PIN B3 IOSTANDARD LVCMOS33} [get_ports {led[12]}]   ;# OK: official XDC B3 = led[12]
set_property -dict {PACKAGE_PIN A3 IOSTANDARD LVCMOS33} [get_ports {led[13]}]   ;# OK: official XDC A3 = led[13]
set_property -dict {PACKAGE_PIN B4 IOSTANDARD LVCMOS33} [get_ports {led[14]}]   ;# OK: official XDC B4 = led[14]
set_property -dict {PACKAGE_PIN A4 IOSTANDARD LVCMOS33} [get_ports {led[15]}]   ;# OK: official XDC A4 = led[15]

## ---------------------------------------------------------------- USB-UART (FTDI)
## uart_rxd is the FPGA's INPUT (driven by the FTDI chip's TXD); uart_txd is the FPGA's
## OUTPUT. Manuals name these from either side: check the direction, not just the name.
set_property -dict {PACKAGE_PIN V12 IOSTANDARD LVCMOS33} [get_ports uart_rxd]   ;# OK: official XDC V12 = UART_rxd
set_property -dict {PACKAGE_PIN U11 IOSTANDARD LVCMOS33} [get_ports uart_txd]   ;# OK: official XDC U11 = UART_txd

## ---------------------------------------------------------------- Pmod JA (12-pin)
## Pins 1-4 top row, 7-10 bottom row (5/11 GND, 6/12 3.3 V). JA1-4, JA7-9 = uo_out[0..6]
## (outputs), JA10 = ui_in[3] (input). On the board the ports may be labelled differently
## (for example "PMOD A"); use any two 12-pin Pmod ports and update fpga/README.md.
set_property IOSTANDARD LVCMOS33 [get_ports {pmod_ja_o[0]}]   ;# PACKAGE_PIN TODO (old guess F4 is 7-seg D1_SEG[0])
set_property IOSTANDARD LVCMOS33 [get_ports {pmod_ja_o[1]}]   ;# PACKAGE_PIN TODO (old guess F3 is 7-seg D1_AN[2])
set_property IOSTANDARD LVCMOS33 [get_ports {pmod_ja_o[2]}]   ;# PACKAGE_PIN TODO (old guess E4 is 7-seg D1_AN[3])
set_property IOSTANDARD LVCMOS33 [get_ports {pmod_ja_o[3]}]   ;# PACKAGE_PIN TODO (old guess D4 is not a package pin of the CSGA324)
set_property IOSTANDARD LVCMOS33 [get_ports {pmod_ja_o[4]}]   ;# PACKAGE_PIN TODO (old guess D3 is not a package pin of the CSGA324)
set_property IOSTANDARD LVCMOS33 [get_ports {pmod_ja_o[5]}]   ;# PACKAGE_PIN TODO (old guess C4 is 7-seg D0_AN[1])
set_property IOSTANDARD LVCMOS33 [get_ports {pmod_ja_o[6]}]   ;# PACKAGE_PIN TODO (old guess D2 is 7-seg D1_SEG[2])
set_property IOSTANDARD LVCMOS33 [get_ports pmod_ja7_i]   ;# PACKAGE_PIN TODO (old guess C2 is 7-seg D1_SEG[3])

## ---------------------------------------------------------------- Pmod JB (12-pin)
## JB1-4 = uio[0..3], JB7-10 = uio[4..7] (bidirectional, through IOBUFs driven by uio_oe).
set_property IOSTANDARD LVCMOS33 [get_ports {pmod_jb[0]}]   ;# PACKAGE_PIN TODO (old guess B1 is 7-seg D1_SEG[4])
set_property IOSTANDARD LVCMOS33 [get_ports {pmod_jb[1]}]   ;# PACKAGE_PIN TODO (old guess A1 is not a package pin of the CSGA324)
set_property IOSTANDARD LVCMOS33 [get_ports {pmod_jb[2]}]   ;# PACKAGE_PIN TODO (old guess B6 is not a package pin of the CSGA324)
set_property IOSTANDARD LVCMOS33 [get_ports {pmod_jb[3]}]   ;# PACKAGE_PIN TODO (old guess A6 is 7-seg D0_SEG[7])
set_property IOSTANDARD LVCMOS33 [get_ports {pmod_jb[4]}]   ;# PACKAGE_PIN TODO (old guess B7 is 7-seg D0_SEG[3])
set_property IOSTANDARD LVCMOS33 [get_ports {pmod_jb[5]}]   ;# PACKAGE_PIN TODO (old guess A7 is 7-seg D0_SEG[4])
set_property IOSTANDARD LVCMOS33 [get_ports {pmod_jb[6]}]   ;# PACKAGE_PIN TODO (old guess C6 is not a package pin of the CSGA324)
set_property IOSTANDARD LVCMOS33 [get_ports {pmod_jb[7]}]   ;# PACKAGE_PIN TODO (old guess C7 is 7-seg D0_AN[2])

## Pmod outputs: modest drive, slow edges (protocol pins run at most a few MHz).
set_property -dict {DRIVE 8 SLEW SLOW} [get_ports {pmod_ja_o[*] pmod_jb[*]}]

## ---------------------------------------------------------------- configuration
set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS TRUE [current_design]
