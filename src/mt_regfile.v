// mt_regfile: 4 threads x 16 registers x 32 bits, 2 read ports + 1 write port.
// Reads are synchronous (address in cycle n, data from cycle n+1). x0 reads as 0 and is
// never written. Not reset: register contents are undefined at power-up, as on any RISC-V.
//
// USE_SRAM = 1: two IHP RM_IHPSG13_2P_64x32_c2 macros, both written through port A,
//   read through port B (one per read port). ~105k um^2 instead of ~194k um^2 of flops.
//   The caller must never read and write the same entry in the same cycle (the pipeline
//   cannot; the debug port waits for an empty D stage).
// USE_SRAM = 0 (default; ASIC and FPGA): flip-flops. The first GitHub chip build failed the
//   power-grid connectivity check with the 2P macros (see docs/STATUS.md), and flops also
//   remove the macro's 5.1 ns read delay from the critical path. formal/regfile_equiv.sby
//   proves both versions identical, so USE_SRAM=1 can come back if area gets tight.
// USE_LATCH = 1 (chip build: VERILOG_DEFINES MT_RF_LATCH in src/config.json): latch storage
//   with one integrated clock gate per register word, as lowRISC Ibex's
//   ibex_register_file_latch. The write data is registered (wdata_q) at the clock edge that
//   ends the write cycle; the word's clock gate (sg13cmos5l_lgcp_1, enable = write decode,
//   captured while clk is low) then opens the word's sg13cmos5l_dlhq_1 latches for the high
//   half of the next cycle. A read registered at the end of that next cycle sees the new
//   value, a read at its start the old one: exactly the flop version's timing, without the
//   per-bit write-enable muxes and with 31 um^2 latches instead of 49 um^2 flops.
//   Hand-instantiated cells exist only in synthesis (SYNTHESIS defined, FORMAL not):
//   simulation and formal use the flop model below, which is cycle-identical.
//   test/test_regfile_latch.py checks the cell netlist against it with timed cell models.
`default_nettype none
`ifdef MT_RF_LATCH
`define MT_RF_LATCH_DEFAULT 1
`else
`define MT_RF_LATCH_DEFAULT 0
`endif
module mt_regfile #(
    parameter USE_SRAM = 0,
    /* verilator lint_off UNUSEDPARAM */ // used only under SYNTHESIS (latch cells)
    parameter USE_LATCH = `MT_RF_LATCH_DEFAULT
    /* verilator lint_on UNUSEDPARAM */
) (
    input  wire        clk,
    input  wire [1:0]  r_hart,
    input  wire [3:0]  r_idx1,
    input  wire [3:0]  r_idx2,
    output wire [31:0] r_data1,
    output wire [31:0] r_data2,
    input  wire        w_en,
    input  wire [1:0]  w_hart,
    input  wire [3:0]  w_idx,
    input  wire [31:0] w_data
);
    wire w_real = w_en && w_idx != 4'd0;
`ifdef SYNTHESIS
`ifdef FORMAL
    localparam LATCH_CELLS = 0;
`else
    localparam LATCH_CELLS = USE_LATCH;
`endif
`else
    localparam LATCH_CELLS = 0;      // simulation: the cycle-identical flop model
`endif

    generate
        if (USE_SRAM) begin : g_sram
            reg zero1, zero2;                    // the registered read was of x0
            always @(posedge clk) begin
                zero1 <= r_idx1 == 4'd0;
                zero2 <= r_idx2 == 4'd0;
            end
            wire [31:0] dout1, dout2;
            /* verilator lint_off PINCONNECTEMPTY */
            RM_IHPSG13_2P_64x32_c2 u_rf1 (
                .A_CLK(clk), .A_MEN(w_real), .A_WEN(w_real), .A_REN(1'b0),
                .A_ADDR({w_hart, w_idx}), .A_DIN(w_data), .A_DLY(1'b1), .A_DOUT(),
                .B_CLK(clk), .B_MEN(1'b1), .B_WEN(1'b0), .B_REN(1'b1),
                .B_ADDR({r_hart, r_idx1}), .B_DIN(32'd0), .B_DLY(1'b1), .B_DOUT(dout1)
            );
            RM_IHPSG13_2P_64x32_c2 u_rf2 (
                .A_CLK(clk), .A_MEN(w_real), .A_WEN(w_real), .A_REN(1'b0),
                .A_ADDR({w_hart, w_idx}), .A_DIN(w_data), .A_DLY(1'b1), .A_DOUT(),
                .B_CLK(clk), .B_MEN(1'b1), .B_WEN(1'b0), .B_REN(1'b1),
                .B_ADDR({r_hart, r_idx2}), .B_DIN(32'd0), .B_DLY(1'b1), .B_DOUT(dout2)
            );
            /* verilator lint_on PINCONNECTEMPTY */
            assign r_data1 = zero1 ? 32'd0 : dout1;
            assign r_data2 = zero2 ? 32'd0 : dout2;
        end else if (LATCH_CELLS) begin : g_latch
            reg  [31:0] wdata_q;                 // stable while a word's latches are open
            reg  [31:0] q1, q2;
            wire [2047:0] words;                 // word e at [32*e +: 32]
            always @(posedge clk) begin
                wdata_q <= w_data;
                q1 <= (r_idx1 == 4'd0) ? 32'd0 : words[{r_hart, r_idx1, 5'd0} +: 32];
                q2 <= (r_idx2 == 4'd0) ? 32'd0 : words[{r_hart, r_idx2, 5'd0} +: 32];
            end
            genvar e, b;
            for (e = 0; e < 64; e = e + 1) begin : g_word
                if (e % 16 == 0) begin : g_x0
                    assign words[32*e +: 32] = 32'd0;      // x0: never read (muxed to 0 above)
                end else begin : g_reg
                    wire gclk;
                    sg13cmos5l_lgcp_1 u_cg (.CLK(clk), .GATE(w_real && {w_hart, w_idx} == e),
                                            .GCLK(gclk));
                    for (b = 0; b < 32; b = b + 1) begin : g_bit
                        sg13cmos5l_dlhq_1 u_l (.GATE(gclk), .D(wdata_q[b]), .Q(words[32*e + b]));
                    end
                end
            end
            assign r_data1 = q1;
            assign r_data2 = q2;
        end else begin : g_flops
            reg [31:0] rf [0:63];
            reg [31:0] q1, q2;
            always @(posedge clk) begin
                q1 <= (r_idx1 == 4'd0) ? 32'd0 : rf[{r_hart, r_idx1}];
                q2 <= (r_idx2 == 4'd0) ? 32'd0 : rf[{r_hart, r_idx2}];
                if (w_real)
                    rf[{w_hart, w_idx}] <= w_data;
            end
            assign r_data1 = q1;
            assign r_data2 = q2;

`ifdef FORMAL
            // An entry changes only when it is the one written, and x0 never changes.
            reg f_past;
            initial f_past = 1'b0;
            always @(posedge clk) f_past <= 1'b1;
            integer f_i;
            always @(posedge clk) if (f_past)
                for (f_i = 0; f_i < 64; f_i = f_i + 1)
                    if (rf[f_i] != $past(rf[f_i]))
                        assert ($past(w_en) && $past({w_hart, w_idx}) == f_i &&
                                f_i[3:0] != 4'd0);
`endif
        end
    endgenerate
endmodule
