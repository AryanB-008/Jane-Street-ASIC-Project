// The SRAM register file behaves exactly like the flop one (same inputs -> same outputs,
// every cycle), under the one rule the core guarantees: no read of the entry being written.
module regfile_equiv (
    input wire clk,
    input wire [1:0] r_hart, input wire [3:0] r_idx1, input wire [3:0] r_idx2,
    input wire w_en, input wire [1:0] w_hart, input wire [3:0] w_idx, input wire [31:0] w_data
);
    wire [31:0] a1, a2, b1, b2;
    mt_regfile #(.USE_SRAM(0)) u_ff (.clk(clk), .r_hart(r_hart), .r_idx1(r_idx1),
        .r_idx2(r_idx2), .r_data1(a1), .r_data2(a2), .w_en(w_en), .w_hart(w_hart),
        .w_idx(w_idx), .w_data(w_data));
    mt_regfile #(.USE_SRAM(1)) u_sr (.clk(clk), .r_hart(r_hart), .r_idx1(r_idx1),
        .r_idx2(r_idx2), .r_data1(b1), .r_data2(b2), .w_en(w_en), .w_hart(w_hart),
        .w_idx(w_idx), .w_data(w_data));

    // Both start undefined, so compare only reads of entries written since the start
    // (x0 is always defined: it reads 0).
    reg [63:0] written = 64'd0;
    reg        f_init = 1'b1;
    reg        v1, v2;          // the registered read was of a defined entry
    always @(posedge clk) begin
        f_init <= 1'b0;
        if (w_en && w_idx != 4'd0) written[{w_hart, w_idx}] <= 1'b1;
        v1 <= r_idx1 == 4'd0 || written[{r_hart, r_idx1}];
        v2 <= r_idx2 == 4'd0 || written[{r_hart, r_idx2}];
    end

    wire wr = w_en && w_idx != 4'd0;
    always @(*) assume (!(wr && {w_hart, w_idx} == {r_hart, r_idx1}));
    always @(*) assume (!(wr && {w_hart, w_idx} == {r_hart, r_idx2}));

    always @(posedge clk) if (!f_init) begin
        if (v1) assert (a1 == b1);
        if (v2) assert (a2 == b2);
    end
endmodule
