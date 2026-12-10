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
`default_nettype none
module mt_regfile #(
    parameter USE_SRAM = 0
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
