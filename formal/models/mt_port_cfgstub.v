// Formal-only stand-in for mt_port in formal/ports.sby: the same CFG register and cfg_n as
// src/mt_port.v (copied lines), every other output free. That cfg == $past(cfg_n) holds for the
// real mt_port is proved in formal/port.sby, so the in-pin selection proof in mt_ports needs
// only this; the full port (FIFOs, counters) would make the solver far too slow.
`default_nettype none
module mt_port (
    input  wire        clk,
    input  wire        rst_n,
    /* verilator lint_off UNUSEDSIGNAL */
    input  wire [31:0] now,
    input  wire        sel,
    input  wire        we,
    input  wire [5:0]  woff,
    input  wire [31:0] wdata,
    output wire [31:0] rdata,
    output wire        ready,
    input  wire        pin_in,
    input  wire        ck_in,
    /* verilator lint_on UNUSEDSIGNAL */
    output wire        data_out,
    output wire        clk_out,
    output wire [31:0] cfg_o,
    output wire [31:0] cfg_n,
    output wire        crc_bit_valid,
    output wire        crc_bit
);
    localparam [5:0] R_CFG = 6'h00;
    reg [31:0] cfg;
    assign cfg_o = cfg;
    wire wr      = sel & we;
    wire n_cfg_w = wr & woff == R_CFG;
    assign cfg_n = !rst_n ? 32'd0 : n_cfg_w ? (wdata & 32'hC07F_FFFF) : cfg;
    always @(posedge clk) begin
        if (!rst_n) cfg <= 32'd0;
        else if (wr && woff == R_CFG) cfg <= wdata & 32'hC07F_FFFF;
    end
    (* anyseq *) reg f_d, f_c, f_rdy, f_v, f_b;
    (* anyseq *) reg [31:0] f_rd;
    assign data_out = f_d;
    assign clk_out = f_c;
    assign ready = f_rdy;
    assign rdata = f_rd;
    assign crc_bit_valid = f_v;
    assign crc_bit = f_b;
endmodule
