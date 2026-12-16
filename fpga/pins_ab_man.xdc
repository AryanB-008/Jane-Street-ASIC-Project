## Pin map "ab_man" (NOT VERIFIED): the chip's pins on the ADJACENT Pmods A and B (both on
## connector J1), with Pmod B as given by the REFERENCE MANUAL Figure 7: Pmod B pins 1-4 = B15 A15 B16 A16, 7-10 = B17 A17 C17 B18.
## The two documents disagree on Pmod B pins 3, 4, 7 and 8 (B16/A16 vs B17/A17); the other
## candidate is pins_ab_sch.xdc. Pins 1, 2, 9, 10 (B15 A15 C17 B18) agree in both.
## Check on the real board with the pin finder (fpga/pinfind/, fpga/README.md) first; then delete
## the PINS_NOT_VERIFIED line in the file that matched (and only that one).
## PINS_NOT_VERIFIED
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

## ---------------------------------------------------------------- Pmod B (J1 upper half)
set_property -dict {PACKAGE_PIN B15 IOSTANDARD LVCMOS33} [get_ports {uo_pin[4]}]    ;# JB1  uo_out[4]  [SCH] JB1_P B15  [RM] B15 (agree)
set_property -dict {PACKAGE_PIN A15 IOSTANDARD LVCMOS33} [get_ports {uo_pin[5]}]    ;# JB2  uo_out[5]  [SCH] JB1_N A15  [RM] A15 (agree)
set_property -dict {PACKAGE_PIN B16 IOSTANDARD LVCMOS33} [get_ports {uo_pin[6]}]    ;# JB3  uo_out[6]  [SCH] B17  [RM] B16  -> man: B16
set_property -dict {PACKAGE_PIN A16 IOSTANDARD LVCMOS33} [get_ports ui3_pin]        ;# JB4  ui_in[3]   [SCH] A17  [RM] A16  -> man: A16
set_property -dict {PACKAGE_PIN B17 IOSTANDARD LVCMOS33} [get_ports {uio_pin[4]}]   ;# JB7  uio[4]     [SCH] B16  [RM] B17  -> man: B17
set_property -dict {PACKAGE_PIN A17 IOSTANDARD LVCMOS33} [get_ports {uio_pin[5]}]   ;# JB8  uio[5]     [SCH] A16  [RM] A17  -> man: A17
set_property -dict {PACKAGE_PIN C17 IOSTANDARD LVCMOS33} [get_ports {uio_pin[6]}]   ;# JB9  uio[6]     [SCH] JB4_P C17  [RM] C17 (agree)
set_property -dict {PACKAGE_PIN B18 IOSTANDARD LVCMOS33} [get_ports {uio_pin[7]}]   ;# JB10 uio[7]     [SCH] JB4_N B18  [RM] B18 (agree)

## Pmod outputs: modest drive, slow edges (protocol pins run at most a few MHz).
set_property -dict {DRIVE 8 SLEW SLOW} [get_ports {uo_pin[*] uio_pin[*]}]
