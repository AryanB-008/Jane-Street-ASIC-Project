## Pin map "ac" (DEFAULT, verified): the chip's pins on Pmod A (J1 lower half) and Pmod C
## (J2 upper half). Every pin is confirmed by both the schematic and the reference manual.
## Sources: see the header of fpga/boolean.xdc ([SCH] schematic Rev V2.1 sheets 5, 11, 12;
## [RM] reference manual Figure 7). Pmod pins 1-4 are one row, 7-10 the other (5/11 GND, 6/12
## 3.3 V). Grouping: the first Pmod carries uo_out[0..3] + uio[0..3], which is every pin that
## all_four.c, uart_echo/hello, i2c_eeprom, ps2_keyboard, spi_flash, dmx_frames and sniff use,
## so one logic-analyzer connector covers those demos. The second Pmod carries uo_out[4..6],
## ui_in[3] and uio[4..7] (ws2812_chain, onewire; jtag_idcode, nec_remote and swd_mem use
## both Pmods).
##
## ---------------------------------------------------------------- Pmod A (J1 lower half)
## [SCH] J1 pins 1-4 = JA1_P JA1_N JA2_P JA2_N, opposite pins 30-27 = JA3_P JA3_N JA4_P JA4_N
set_property -dict {PACKAGE_PIN B13 IOSTANDARD LVCMOS33} [get_ports {uo_pin[0]}]    ;# JA1  uo_out[0]  [SCH] JA1_P B13  [RM] B13
set_property -dict {PACKAGE_PIN A13 IOSTANDARD LVCMOS33} [get_ports {uo_pin[1]}]    ;# JA2  uo_out[1]  [SCH] JA1_N A13  [RM] A13
set_property -dict {PACKAGE_PIN B14 IOSTANDARD LVCMOS33} [get_ports {uo_pin[2]}]    ;# JA3  uo_out[2]  [SCH] JA2_P B14  [RM] B14
set_property -dict {PACKAGE_PIN A14 IOSTANDARD LVCMOS33} [get_ports {uo_pin[3]}]    ;# JA4  uo_out[3]  [SCH] JA2_N A14  [RM] A14
set_property -dict {PACKAGE_PIN E12 IOSTANDARD LVCMOS33} [get_ports {uio_pin[0]}]   ;# JA7  uio[0]     [SCH] JA3_P E12  [RM] E12
set_property -dict {PACKAGE_PIN D12 IOSTANDARD LVCMOS33} [get_ports {uio_pin[1]}]   ;# JA8  uio[1]     [SCH] JA3_N D12  [RM] D12
set_property -dict {PACKAGE_PIN C13 IOSTANDARD LVCMOS33} [get_ports {uio_pin[2]}]   ;# JA9  uio[2]     [SCH] JA4_P C13  [RM] C13
set_property -dict {PACKAGE_PIN C14 IOSTANDARD LVCMOS33} [get_ports {uio_pin[3]}]   ;# JA10 uio[3]     [SCH] JA4_N C14  [RM] C14

## ---------------------------------------------------------------- Pmod C (J2 upper half)
## [SCH] J2 pins 1-4 = JC1_P JC1_N JC2_P JC2_N, opposite pins 30-27 = JC3_P JC3_N JC4_P JC4_N
set_property -dict {PACKAGE_PIN T6 IOSTANDARD LVCMOS33} [get_ports {uo_pin[4]}]    ;# JC1  uo_out[4]  [SCH] JC1_P T6  [RM] T6
set_property -dict {PACKAGE_PIN T5 IOSTANDARD LVCMOS33} [get_ports {uo_pin[5]}]    ;# JC2  uo_out[5]  [SCH] JC1_N T5  [RM] T5
set_property -dict {PACKAGE_PIN R5 IOSTANDARD LVCMOS33} [get_ports {uo_pin[6]}]    ;# JC3  uo_out[6]  [SCH] JC2_P R5  [RM] R5
set_property -dict {PACKAGE_PIN T4 IOSTANDARD LVCMOS33} [get_ports ui3_pin]        ;# JC4  ui_in[3]   [SCH] JC2_N T4  [RM] T4
set_property -dict {PACKAGE_PIN R7 IOSTANDARD LVCMOS33} [get_ports {uio_pin[4]}]   ;# JC7  uio[4]     [SCH] JC3_P R7  [RM] R7
set_property -dict {PACKAGE_PIN R6 IOSTANDARD LVCMOS33} [get_ports {uio_pin[5]}]   ;# JC8  uio[5]     [SCH] JC3_N R6  [RM] R6
set_property -dict {PACKAGE_PIN P6 IOSTANDARD LVCMOS33} [get_ports {uio_pin[6]}]   ;# JC9  uio[6]     [SCH] JC4_P P6  [RM] P6
set_property -dict {PACKAGE_PIN P5 IOSTANDARD LVCMOS33} [get_ports {uio_pin[7]}]   ;# JC10 uio[7]     [SCH] JC4_N P5  [RM] P5

## Pmod outputs: modest drive, slow edges (protocol pins run at most a few MHz).
set_property -dict {DRIVE 8 SLEW SLOW} [get_ports {uo_pin[*] uio_pin[*]}]
