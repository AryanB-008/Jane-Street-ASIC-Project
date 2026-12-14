## Timing constraints for mt_fpga_top (board-independent; pins are in boolean.xdc).

## 100 MHz board oscillator. Vivado derives the MMCM output clock (60 or 50 MHz) from this
## automatically; build.tcl reports it with report_clocks.
create_clock -name clk100 -period 10.000 [get_ports clk100]

## Every board input is asynchronous and goes through a two-flop synchronizer inside the
## design (chip pins: mt_top / mt_spi_dbg; UART: mt_uart_rx; button: mt_fpga_top), and no
## output has a timing relation to an outside clock (protocol timing is set by the chip's
## cycle counter, not by I/O delays). So no I/O path is timed.
set_false_path -from [get_ports {btn_rst sw[*] uart_rxd pmod_ja7_i pmod_jc[*]}]
set_false_path -to   [get_ports {led[*] uart_txd pmod_ja_o[*] pmod_jc[*]}]

## The reset counter is cleared asynchronously by MMCM `locked`. LOCKED is an untimed MMCM
## output (not a timing startpoint), so it needs no constraint: a set_false_path -from it is
## rejected by Vivado as "no valid startpoints" (Constraints 18-513).
