// Small synchronous FIFO (first-word fall-through: `dout` is the oldest entry while
// `!empty`). A push when full or a pop when empty is ignored. 2**LOG2 entries.
`default_nettype none
module mt_fifo #(
    parameter W = 8,
    parameter LOG2 = 5
) (
    input  wire         clk,
    input  wire         rst,
    input  wire         push,
    input  wire [W-1:0] din,
    input  wire         pop,
    output wire [W-1:0] dout,
    output wire         empty,
    output wire         full
);
    reg [W-1:0]  mem [0:(1 << LOG2) - 1];
    reg [LOG2:0] wp, rp;                   // one extra bit tells full from empty

    assign empty = wp == rp;
    assign full  = wp == {~rp[LOG2], rp[LOG2-1:0]};
    assign dout  = mem[rp[LOG2-1:0]];

    always @(posedge clk) begin
        if (rst) begin
            wp <= {(LOG2 + 1){1'b0}};
            rp <= {(LOG2 + 1){1'b0}};
        end else begin
            if (push && !full) begin
                mem[wp[LOG2-1:0]] <= din;
                wp <= wp + 1'b1;
            end
            if (pop && !empty)
                rp <= rp + 1'b1;
        end
    end
endmodule
