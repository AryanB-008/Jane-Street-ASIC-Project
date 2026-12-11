`default_nettype none
`timescale 1ns / 1ps
// fpga/mt_sram.v next to the IHP macro model the chip uses (the same connection as
// src/mt_sram.v), both driven by the same inputs, for a cycle-by-cycle comparison.
module tb_sram_eq ();
    reg         clk = 0, en = 0, we = 0;
    reg  [3:0]  wmask = 0;
    reg  [9:0]  addr = 0;
    reg  [31:0] wdata = 0;
    wire [31:0] rdata_fpga, rdata_ihp;
    wire [31:0] bm = {{8{wmask[3]}}, {8{wmask[2]}}, {8{wmask[1]}}, {8{wmask[0]}}};

    mt_sram #(.AW(10)) u_fpga (.clk(clk), .en(en), .we(we), .wmask(wmask), .addr(addr),
                               .wdata(wdata), .rdata(rdata_fpga));

    RM_IHPSG13_1P_1024x32_c2_bm_bist u_ihp (
        .A_CLK(clk), .A_MEN(en), .A_WEN(en & we), .A_REN(en & ~we),
        .A_ADDR(addr), .A_DIN(wdata), .A_DLY(1'b1), .A_DOUT(rdata_ihp), .A_BM(bm),
        .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0),
        .A_BIST_REN(1'b0), .A_BIST_ADDR(10'd0), .A_BIST_DIN(32'd0), .A_BIST_BM(32'd0)
    );
endmodule
