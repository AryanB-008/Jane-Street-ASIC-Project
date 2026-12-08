`default_nettype none
`timescale 1ns / 1ps
// Testbench for mt_sram: one 1K and one 2K instance sharing the inputs.
module tb_sram ();
    reg clk = 0, en = 0, we = 0;
    reg [3:0] wmask = 0;
    reg [10:0] addr = 0;
    reg [31:0] wdata = 0;
    reg sel2k = 0;               // which instance gets en
    wire [31:0] rdata1k, rdata2k;
    mt_sram #(.AW(10)) u1k (.clk(clk), .en(en & ~sel2k), .we(we), .wmask(wmask),
                            .addr(addr[9:0]), .wdata(wdata), .rdata(rdata1k));
    mt_sram #(.AW(11)) u2k (.clk(clk), .en(en & sel2k), .we(we), .wmask(wmask),
                            .addr(addr), .wdata(wdata), .rdata(rdata2k));
endmodule
