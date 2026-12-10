`default_nettype none
`timescale 1ns / 1ps
// Testbench for mt_crc (Plan 2, Task 7): the unit alone, every input driven by cocotb.
module tb_crc ();
    reg         clk = 0, rst_n = 0;
    reg         cfg_we = 0, poly_we = 0, val_we = 0, bit_valid = 0, bit_in = 0;
    reg  [8:0]  cfg_wdata = 0;
    reg  [31:0] poly_wdata = 0, val_wdata = 0;
    wire [8:0]  cfg;
    wire [31:0] poly, value;
    mt_crc u_crc (.clk(clk), .rst_n(rst_n),
                  .cfg_we(cfg_we), .cfg_wdata(cfg_wdata), .cfg(cfg),
                  .poly_we(poly_we), .poly_wdata(poly_wdata), .poly(poly),
                  .val_we(val_we), .val_wdata(val_wdata), .value(value),
                  .bit_valid(bit_valid), .bit_in(bit_in));
endmodule
