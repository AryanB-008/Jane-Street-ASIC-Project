## Pin assignments for mt_fpga_top on the Real Digital Boolean Board UPGRADE version
## (XC7S50-1CSGA324; the Pmod+ connectors J1/J2 are only fitted on the Upgrade board).
##
## Every pin verified 2026-12-14 against Real Digital's own documents (local copies in
## tools/boolean-board/, git-ignored; re-download and compare the SHA-256 to re-check):
##  [XDC] official constraints file, https://www.realdigital.org/downloads/8d5c167add28c014173edcf51db78bb9.txt
##        SHA-256 4ad1c2f9a5f08219b03914ae65b44e4f0382c0aa8c0f35bd4a0513b8e1c2a6d3 (Boolean.xdc)
##  [SCH] schematic Rev V2.1, https://www.realdigital.org/downloads/63f9a8205ebd9c2e8c2d265ad25097dc.pdf
##        SHA-256 c4a874a781e60491897f2eaebf6fd5eb0c95cd983eb1cc92fc75d952b2381c4a (Boolean_schematic.pdf)
##        sheet 5 PMODs, sheet 9 USB-UART, sheet 11 banks 14-16, sheet 12 banks 34-35, sheet 13 VCCO
##  [RM]  reference manual, https://www.realdigital.org/doc/02013cd17602c8af749f00561f88ae21
##        SHA-256 e617027158f126ff6748fef85fe053e0dd1e9004d6ca10e666aacfe154669d08 (Boolean_reference_manual.html)
##        and its Figure 7 (expansion connectors, Pmod pin -> FPGA pin),
##        https://www.realdigital.org/img/f12e7f625e1fb824f33b5953e8603bb6.svg
##        SHA-256 d442b85c76f2201ceb6f6aa5f999567d2f20db42056060c9b20e5722d318826e (Boolean_manual_fig7_expansion.svg)
## I/O standard: all banks' VCCO are on the 3.3 V rail [SCH sheet 13] -> LVCMOS33 everywhere.
##
## Pmod choice: Pmod A (J1 bottom) and Pmod C (J2 top). Both sources agree pin by pin for Pmods
## A, C and D. They DISAGREE for Pmod B (J1 top): [SCH] puts B16/A16 on Pmod pins 7/8 and
## B17/A17 on pins 3/4, [RM] Figure 7 the other way round; so Pmod B is not used.

## ---------------------------------------------------------------- 100 MHz oscillator
set_property -dict {PACKAGE_PIN F14 IOSTANDARD LVCMOS33} [get_ports clk100]   ;# [XDC] clk F14; [RM] MRCC pin F14

## ---------------------------------------------------------------- buttons, switches
## BTN0 = chip reset. Active high: [RM] GPIO "pushbuttons ... output a '1' only while actively
## pressed", matching btn_s <= {btn_s[0], btn_rst} in mt_fpga_top.v.
set_property -dict {PACKAGE_PIN J2 IOSTANDARD LVCMOS33} [get_ports btn_rst]   ;# [XDC] btn[0] J2; [SCH] sheet 12 BTN0 -> J2
## SW0..SW3 -> ui_in[4..7] (GPIO 16..19)
set_property -dict {PACKAGE_PIN V2 IOSTANDARD LVCMOS33} [get_ports {sw[0]}]   ;# [XDC] V2 = sw[0]
set_property -dict {PACKAGE_PIN U2 IOSTANDARD LVCMOS33} [get_ports {sw[1]}]   ;# [XDC] U2 = sw[1]
set_property -dict {PACKAGE_PIN U1 IOSTANDARD LVCMOS33} [get_ports {sw[2]}]   ;# [XDC] U1 = sw[2]
set_property -dict {PACKAGE_PIN T2 IOSTANDARD LVCMOS33} [get_ports {sw[3]}]   ;# [XDC] T2 = sw[3]

## ---------------------------------------------------------------- LEDs LD0..LD15
set_property -dict {PACKAGE_PIN G1 IOSTANDARD LVCMOS33} [get_ports {led[0]}]    ;# [XDC] G1 = led[0]
set_property -dict {PACKAGE_PIN G2 IOSTANDARD LVCMOS33} [get_ports {led[1]}]    ;# [XDC] G2 = led[1]
set_property -dict {PACKAGE_PIN F1 IOSTANDARD LVCMOS33} [get_ports {led[2]}]    ;# [XDC] F1 = led[2]
set_property -dict {PACKAGE_PIN F2 IOSTANDARD LVCMOS33} [get_ports {led[3]}]    ;# [XDC] F2 = led[3]
set_property -dict {PACKAGE_PIN E1 IOSTANDARD LVCMOS33} [get_ports {led[4]}]    ;# [XDC] E1 = led[4]
set_property -dict {PACKAGE_PIN E2 IOSTANDARD LVCMOS33} [get_ports {led[5]}]    ;# [XDC] E2 = led[5]
set_property -dict {PACKAGE_PIN E3 IOSTANDARD LVCMOS33} [get_ports {led[6]}]    ;# [XDC] E3 = led[6]
set_property -dict {PACKAGE_PIN E5 IOSTANDARD LVCMOS33} [get_ports {led[7]}]    ;# [XDC] E5 = led[7]
set_property -dict {PACKAGE_PIN E6 IOSTANDARD LVCMOS33} [get_ports {led[8]}]    ;# [XDC] E6 = led[8]
set_property -dict {PACKAGE_PIN C3 IOSTANDARD LVCMOS33} [get_ports {led[9]}]    ;# [XDC] C3 = led[9]
set_property -dict {PACKAGE_PIN B2 IOSTANDARD LVCMOS33} [get_ports {led[10]}]   ;# [XDC] B2 = led[10]
set_property -dict {PACKAGE_PIN A2 IOSTANDARD LVCMOS33} [get_ports {led[11]}]   ;# [XDC] A2 = led[11]
set_property -dict {PACKAGE_PIN B3 IOSTANDARD LVCMOS33} [get_ports {led[12]}]   ;# [XDC] B3 = led[12]
set_property -dict {PACKAGE_PIN A3 IOSTANDARD LVCMOS33} [get_ports {led[13]}]   ;# [XDC] A3 = led[13]
set_property -dict {PACKAGE_PIN B4 IOSTANDARD LVCMOS33} [get_ports {led[14]}]   ;# [XDC] B4 = led[14]
set_property -dict {PACKAGE_PIN A4 IOSTANDARD LVCMOS33} [get_ports {led[15]}]   ;# [XDC] A4 = led[15]

## ---------------------------------------------------------------- USB-UART (FTDI)
## uart_rxd is the FPGA's INPUT, uart_txd its OUTPUT. [SCH] sheet 9: FT2232H BDBUS0 (pin 38, the
## FTDI's TXD output in UART mode) drives net UART_TXD_IN, which sheet 11 puts on V12; BDBUS1
## (pin 39, FTDI RXD input) is UART_RXD_OUT on U11. [XDC] calls them UART_rxd V12 / UART_txd U11.
set_property -dict {PACKAGE_PIN V12 IOSTANDARD LVCMOS33} [get_ports uart_rxd]   ;# [XDC] UART_rxd V12; [SCH] UART_TXD_IN (FTDI TXD) -> FPGA in
set_property -dict {PACKAGE_PIN U11 IOSTANDARD LVCMOS33} [get_ports uart_txd]   ;# [XDC] UART_txd U11; [SCH] UART_RXD_OUT (FTDI RXD) <- FPGA out

## ---------------------------------------------------------------- Pmod A ("JA", J1 lower half)
## Pmod pins 1-4 one row, 7-10 the other (5/11 GND, 6/12 3.3 V). JA1-4, JA7-9 = uo_out[0..6]
## (outputs, GPIO 0..6), JA10 = ui_in[3] (input, GPIO 15). [SCH] sheet 5 J1 pins 1-4 = JA1_P,
## JA1_N, JA2_P, JA2_N, pins 30-27 (opposite) = JA3_P, JA3_N, JA4_P, JA4_N; sheet 11 balls.
set_property -dict {PACKAGE_PIN B13 IOSTANDARD LVCMOS33} [get_ports {pmod_ja_o[0]}]   ;# JA1  [SCH] JA1_P B13  [RM] B13
set_property -dict {PACKAGE_PIN A13 IOSTANDARD LVCMOS33} [get_ports {pmod_ja_o[1]}]   ;# JA2  [SCH] JA1_N A13  [RM] A13
set_property -dict {PACKAGE_PIN B14 IOSTANDARD LVCMOS33} [get_ports {pmod_ja_o[2]}]   ;# JA3  [SCH] JA2_P B14  [RM] B14
set_property -dict {PACKAGE_PIN A14 IOSTANDARD LVCMOS33} [get_ports {pmod_ja_o[3]}]   ;# JA4  [SCH] JA2_N A14  [RM] A14
set_property -dict {PACKAGE_PIN E12 IOSTANDARD LVCMOS33} [get_ports {pmod_ja_o[4]}]   ;# JA7  [SCH] JA3_P E12  [RM] E12
set_property -dict {PACKAGE_PIN D12 IOSTANDARD LVCMOS33} [get_ports {pmod_ja_o[5]}]   ;# JA8  [SCH] JA3_N D12  [RM] D12
set_property -dict {PACKAGE_PIN C13 IOSTANDARD LVCMOS33} [get_ports {pmod_ja_o[6]}]   ;# JA9  [SCH] JA4_P C13  [RM] C13
set_property -dict {PACKAGE_PIN C14 IOSTANDARD LVCMOS33} [get_ports pmod_ja7_i]       ;# JA10 [SCH] JA4_N C14  [RM] C14

## ---------------------------------------------------------------- Pmod C ("JC", J2 upper half)
## JC1-4 = uio[0..3], JC7-10 = uio[4..7] (bidirectional through IOBUFs driven by uio_oe; GPIO
## 7..14). [SCH] sheet 5 J2 pins 1-4 = JC1_P, JC1_N, JC2_P, JC2_N, pins 30-27 = JC3_P, JC3_N,
## JC4_P, JC4_N; sheet 12 balls.
set_property -dict {PACKAGE_PIN T6 IOSTANDARD LVCMOS33} [get_ports {pmod_jc[0]}]   ;# JC1  [SCH] JC1_P T6  [RM] T6
set_property -dict {PACKAGE_PIN T5 IOSTANDARD LVCMOS33} [get_ports {pmod_jc[1]}]   ;# JC2  [SCH] JC1_N T5  [RM] T5
set_property -dict {PACKAGE_PIN R5 IOSTANDARD LVCMOS33} [get_ports {pmod_jc[2]}]   ;# JC3  [SCH] JC2_P R5  [RM] R5
set_property -dict {PACKAGE_PIN T4 IOSTANDARD LVCMOS33} [get_ports {pmod_jc[3]}]   ;# JC4  [SCH] JC2_N T4  [RM] T4
set_property -dict {PACKAGE_PIN R7 IOSTANDARD LVCMOS33} [get_ports {pmod_jc[4]}]   ;# JC7  [SCH] JC3_P R7  [RM] R7
set_property -dict {PACKAGE_PIN R6 IOSTANDARD LVCMOS33} [get_ports {pmod_jc[5]}]   ;# JC8  [SCH] JC3_N R6  [RM] R6
set_property -dict {PACKAGE_PIN P6 IOSTANDARD LVCMOS33} [get_ports {pmod_jc[6]}]   ;# JC9  [SCH] JC4_P P6  [RM] P6
set_property -dict {PACKAGE_PIN P5 IOSTANDARD LVCMOS33} [get_ports {pmod_jc[7]}]   ;# JC10 [SCH] JC4_N P5  [RM] P5

## Pmod outputs: modest drive, slow edges (protocol pins run at most a few MHz).
set_property -dict {DRIVE 8 SLEW SLOW} [get_ports {pmod_ja_o[*] pmod_jc[*]}]

## ---------------------------------------------------------------- configuration
set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS TRUE [current_design]
