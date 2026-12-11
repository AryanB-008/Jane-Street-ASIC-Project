## Pin assignments for mt_fpga_top on the Real Digital Boolean Board (XC7S50-1CSGA324).
##
## !!! EVERY PACKAGE_PIN BELOW IS UNVERIFIED !!!
## They were written from memory, without the board files. Before the first build, check each
## one against the Boolean Board reference manual / Real Digital's master XDC
## (Boolean.xdc) and the schematic, fix any that differ, then delete the PINS_NOT_VERIFIED
## line below. fpga/build.tcl refuses to run while that line is present.
##   confidence "medium": recalled from the master XDC, likely right, still check.
##   confidence "LOW":    a guess; expect to replace it.
## The I/O bank voltage on this board is 3.3 V for all user I/O (check that too).
##
## PINS_NOT_VERIFIED

## ---------------------------------------------------------------- 100 MHz oscillator
set_property -dict {PACKAGE_PIN F14 IOSTANDARD LVCMOS33} [get_ports clk100]   ;# VERIFY (medium)

## ---------------------------------------------------------------- buttons, switches
## BTN0 = chip reset (active high: pressed = 1). VERIFY polarity too.
set_property -dict {PACKAGE_PIN J2 IOSTANDARD LVCMOS33} [get_ports btn_rst]   ;# VERIFY BTN0 (medium)
## SW0..SW3 -> ui_in[4..7] (GPIO 16..19)
set_property -dict {PACKAGE_PIN V2 IOSTANDARD LVCMOS33} [get_ports {sw[0]}]   ;# VERIFY SW0 (medium)
set_property -dict {PACKAGE_PIN U2 IOSTANDARD LVCMOS33} [get_ports {sw[1]}]   ;# VERIFY SW1 (medium)
set_property -dict {PACKAGE_PIN U1 IOSTANDARD LVCMOS33} [get_ports {sw[2]}]   ;# VERIFY SW2 (medium)
set_property -dict {PACKAGE_PIN T2 IOSTANDARD LVCMOS33} [get_ports {sw[3]}]   ;# VERIFY SW3 (medium)

## ---------------------------------------------------------------- LEDs LD0..LD15
set_property -dict {PACKAGE_PIN G1 IOSTANDARD LVCMOS33} [get_ports {led[0]}]    ;# VERIFY LD0 (medium)
set_property -dict {PACKAGE_PIN G2 IOSTANDARD LVCMOS33} [get_ports {led[1]}]    ;# VERIFY LD1 (medium)
set_property -dict {PACKAGE_PIN F1 IOSTANDARD LVCMOS33} [get_ports {led[2]}]    ;# VERIFY LD2 (medium)
set_property -dict {PACKAGE_PIN F2 IOSTANDARD LVCMOS33} [get_ports {led[3]}]    ;# VERIFY LD3 (medium)
set_property -dict {PACKAGE_PIN E1 IOSTANDARD LVCMOS33} [get_ports {led[4]}]    ;# VERIFY LD4 (medium)
set_property -dict {PACKAGE_PIN E2 IOSTANDARD LVCMOS33} [get_ports {led[5]}]    ;# VERIFY LD5 (medium)
set_property -dict {PACKAGE_PIN E3 IOSTANDARD LVCMOS33} [get_ports {led[6]}]    ;# VERIFY LD6 (medium)
set_property -dict {PACKAGE_PIN E5 IOSTANDARD LVCMOS33} [get_ports {led[7]}]    ;# VERIFY LD7 (medium)
set_property -dict {PACKAGE_PIN E6 IOSTANDARD LVCMOS33} [get_ports {led[8]}]    ;# VERIFY LD8 (medium)
set_property -dict {PACKAGE_PIN C3 IOSTANDARD LVCMOS33} [get_ports {led[9]}]    ;# VERIFY LD9 (medium)
set_property -dict {PACKAGE_PIN B2 IOSTANDARD LVCMOS33} [get_ports {led[10]}]   ;# VERIFY LD10 (medium)
set_property -dict {PACKAGE_PIN A2 IOSTANDARD LVCMOS33} [get_ports {led[11]}]   ;# VERIFY LD11 (medium)
set_property -dict {PACKAGE_PIN B3 IOSTANDARD LVCMOS33} [get_ports {led[12]}]   ;# VERIFY LD12 (medium)
set_property -dict {PACKAGE_PIN A3 IOSTANDARD LVCMOS33} [get_ports {led[13]}]   ;# VERIFY LD13 (medium)
set_property -dict {PACKAGE_PIN B4 IOSTANDARD LVCMOS33} [get_ports {led[14]}]   ;# VERIFY LD14 (medium)
set_property -dict {PACKAGE_PIN A4 IOSTANDARD LVCMOS33} [get_ports {led[15]}]   ;# VERIFY LD15 (medium)

## ---------------------------------------------------------------- USB-UART (FTDI)
## uart_rxd is the FPGA's INPUT (driven by the FTDI chip's TXD); uart_txd is the FPGA's
## OUTPUT. Manuals name these from either side: check the direction, not just the name.
set_property -dict {PACKAGE_PIN V12 IOSTANDARD LVCMOS33} [get_ports uart_rxd]   ;# VERIFY (LOW)
set_property -dict {PACKAGE_PIN U11 IOSTANDARD LVCMOS33} [get_ports uart_txd]   ;# VERIFY (LOW)

## ---------------------------------------------------------------- Pmod JA (12-pin)
## Pins 1-4 top row, 7-10 bottom row (5/11 GND, 6/12 3.3 V). JA1-4, JA7-9 = uo_out[0..6]
## (outputs), JA10 = ui_in[3] (input). On the board the ports may be labelled differently
## (for example "PMOD A"); use any two 12-pin Pmod ports and update fpga/README.md.
set_property -dict {PACKAGE_PIN F4 IOSTANDARD LVCMOS33} [get_ports {pmod_ja_o[0]}]   ;# VERIFY JA1 (LOW)
set_property -dict {PACKAGE_PIN F3 IOSTANDARD LVCMOS33} [get_ports {pmod_ja_o[1]}]   ;# VERIFY JA2 (LOW)
set_property -dict {PACKAGE_PIN E4 IOSTANDARD LVCMOS33} [get_ports {pmod_ja_o[2]}]   ;# VERIFY JA3 (LOW)
set_property -dict {PACKAGE_PIN D4 IOSTANDARD LVCMOS33} [get_ports {pmod_ja_o[3]}]   ;# VERIFY JA4 (LOW)
set_property -dict {PACKAGE_PIN D3 IOSTANDARD LVCMOS33} [get_ports {pmod_ja_o[4]}]   ;# VERIFY JA7 (LOW)
set_property -dict {PACKAGE_PIN C4 IOSTANDARD LVCMOS33} [get_ports {pmod_ja_o[5]}]   ;# VERIFY JA8 (LOW)
set_property -dict {PACKAGE_PIN D2 IOSTANDARD LVCMOS33} [get_ports {pmod_ja_o[6]}]   ;# VERIFY JA9 (LOW)
set_property -dict {PACKAGE_PIN C2 IOSTANDARD LVCMOS33} [get_ports pmod_ja7_i]       ;# VERIFY JA10 (LOW)

## ---------------------------------------------------------------- Pmod JB (12-pin)
## JB1-4 = uio[0..3], JB7-10 = uio[4..7] (bidirectional, through IOBUFs driven by uio_oe).
set_property -dict {PACKAGE_PIN B1 IOSTANDARD LVCMOS33} [get_ports {pmod_jb[0]}]   ;# VERIFY JB1 (LOW)
set_property -dict {PACKAGE_PIN A1 IOSTANDARD LVCMOS33} [get_ports {pmod_jb[1]}]   ;# VERIFY JB2 (LOW)
set_property -dict {PACKAGE_PIN B6 IOSTANDARD LVCMOS33} [get_ports {pmod_jb[2]}]   ;# VERIFY JB3 (LOW)
set_property -dict {PACKAGE_PIN A6 IOSTANDARD LVCMOS33} [get_ports {pmod_jb[3]}]   ;# VERIFY JB4 (LOW)
set_property -dict {PACKAGE_PIN B7 IOSTANDARD LVCMOS33} [get_ports {pmod_jb[4]}]   ;# VERIFY JB7 (LOW)
set_property -dict {PACKAGE_PIN A7 IOSTANDARD LVCMOS33} [get_ports {pmod_jb[5]}]   ;# VERIFY JB8 (LOW)
set_property -dict {PACKAGE_PIN C6 IOSTANDARD LVCMOS33} [get_ports {pmod_jb[6]}]   ;# VERIFY JB9 (LOW)
set_property -dict {PACKAGE_PIN C7 IOSTANDARD LVCMOS33} [get_ports {pmod_jb[7]}]   ;# VERIFY JB10 (LOW)

## Pmod outputs: modest drive, slow edges (protocol pins run at most a few MHz).
set_property -dict {DRIVE 8 SLEW SLOW} [get_ports {pmod_ja_o[*] pmod_jb[*]}]

## ---------------------------------------------------------------- configuration
set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS TRUE [current_design]
