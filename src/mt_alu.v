// mt_alu: RV32I ALU. op = {sub/sra, funct3}.
`default_nettype none
module mt_alu (
    input  wire [3:0]  op,
    input  wire [31:0] a,
    input  wire [31:0] b,
    output reg  [31:0] y
);
    wire        sub  = op == 4'b1000;
    wire [32:0] diff = {1'b0, a} - {1'b0, b};              // diff[32] = borrow = a <u b
    wire        ltu  = diff[32];
    wire        lt   = (a[31] ^ b[31]) ? a[31] : ltu;
    wire [31:0] sum  = sub ? diff[31:0] : a + b;
    wire [4:0]  sh   = b[4:0];
    wire [31:0] sra  = $signed(a) >>> sh;

    always @(*) begin
        case (op[2:0])
            3'd0: y = sum;
            3'd1: y = a << sh;
            3'd2: y = {31'd0, lt};
            3'd3: y = {31'd0, ltu};
            3'd4: y = a ^ b;
            3'd5: y = op[3] ? sra : a >> sh;
            3'd6: y = a | b;
            default: y = a & b;
        endcase
    end
endmodule
