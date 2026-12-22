// mt_sram: 32-bit single-port SRAM wrapper around the IHP SG13CMOS5L macros.
// - Synchronous: a read issued in cycle n (en=1, we=0) shows rdata from cycle n+1 on;
//   rdata then holds until the next read.
// - Byte write mask; a write does not change rdata.
// - AW selects the macro: 10 -> 1024x32 (4 KB), 11 -> 2048x32 (8 KB).
// - The macro ignores A_WEN/A_REN while A_MEN is low (and its liberty checks their setup only
//   when A_MEN is high), so en drives A_MEN alone.
// - BIST port tied off, A_DLY tied high as the macro requires.
`default_nettype none
module mt_sram #(
    parameter AW = 10
) (
    input  wire          clk,
    input  wire          en,
    input  wire          we,
    input  wire [3:0]    wmask,
    input  wire [AW-1:0] addr,
    input  wire [31:0]   wdata,
    output wire [31:0]   rdata
);
    wire [31:0] bm = {{8{wmask[3]}}, {8{wmask[2]}}, {8{wmask[1]}}, {8{wmask[0]}}};

    generate
        if (AW == 10) begin : g_1k
            RM_IHPSG13_1P_1024x32_c2_bm_bist u_mem (
                .A_CLK(clk), .A_MEN(en), .A_WEN(we), .A_REN(~we),
                .A_ADDR(addr), .A_DIN(wdata), .A_DLY(1'b1), .A_DOUT(rdata), .A_BM(bm),
                .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0),
                .A_BIST_REN(1'b0), .A_BIST_ADDR({AW{1'b0}}), .A_BIST_DIN(32'd0),
                .A_BIST_BM(32'd0)
            );
        end else if (AW == 11) begin : g_2k
            RM_IHPSG13_1P_2048x32_c2_bm_bist u_mem (
                .A_CLK(clk), .A_MEN(en), .A_WEN(we), .A_REN(~we),
                .A_ADDR(addr), .A_DIN(wdata), .A_DLY(1'b1), .A_DOUT(rdata), .A_BM(bm),
                .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0),
                .A_BIST_REN(1'b0), .A_BIST_ADDR({AW{1'b0}}), .A_BIST_DIN(32'd0),
                .A_BIST_BM(32'd0)
            );
        end else begin : g_bad
            // Unsupported size: fail elaboration.
            mt_sram_unsupported_AW u_bad ();
        end
    endgenerate
endmodule
