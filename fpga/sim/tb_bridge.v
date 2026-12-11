`default_nettype none
`timescale 1ns / 1ps
// Testbench for the UART->SPI bridge alone. A short TIMEOUT so the stalled-frame recovery
// can be tested quickly. The SPI side is looped through a simple model in the cocotb test.
module tb_bridge ();
`ifndef NO_WAVES
    initial begin
        $dumpfile("tb_bridge.fst");
        $dumpvars(0, tb_bridge);
        #1;
    end
`endif
    reg  clk, rst, uart_rx, spi_miso;
    wire uart_tx, spi_sck, spi_cs_n, spi_mosi, active, err;
    mt_uart_spi_bridge #(.CLK_HZ(60_000_000), .BAUD(6_000_000), .HALF(4), .TIMEOUT(3000)) dut (
        .clk(clk), .rst(rst), .uart_rx(uart_rx), .uart_tx(uart_tx), .spi_sck(spi_sck),
        .spi_cs_n(spi_cs_n), .spi_mosi(spi_mosi), .spi_miso(spi_miso), .active(active),
        .err(err)
    );
endmodule
