// mt_regfile: 4 threads x 16 registers x 32 bits, 2 read ports + 1 write port.
// Reads are synchronous (address in cycle n, data from cycle n+1), so this flop version can be
// swapped for a two-port SRAM macro without changing the pipeline. x0 reads as 0 and is
// never written. Not reset: register contents are undefined at power-up, as on any RISC-V.
`default_nettype none
module mt_regfile (
    input  wire        clk,
    input  wire [1:0]  r_hart,
    input  wire [3:0]  r_idx1,
    input  wire [3:0]  r_idx2,
    output reg  [31:0] r_data1,
    output reg  [31:0] r_data2,
    input  wire        w_en,
    input  wire [1:0]  w_hart,
    input  wire [3:0]  w_idx,
    input  wire [31:0] w_data
);
    reg [31:0] rf [0:63];

    always @(posedge clk) begin
        r_data1 <= (r_idx1 == 4'd0) ? 32'd0 : rf[{r_hart, r_idx1}];
        r_data2 <= (r_idx2 == 4'd0) ? 32'd0 : rf[{r_hart, r_idx2}];
        if (w_en && w_idx != 4'd0)
            rf[{w_hart, w_idx}] <= w_data;
    end
endmodule
