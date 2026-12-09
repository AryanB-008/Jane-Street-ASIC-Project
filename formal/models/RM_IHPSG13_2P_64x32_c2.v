// Formal-only model of the IHP RM_IHPSG13_2P_64x32_c2 macro, written from the behaviour of
// IHP's RM_IHPSG13_2P_core_behavioral_ideal.v (synchronous ports, write-through when a port
// writes with REN set, output held otherwise). Yosys cannot read IHP's model ($realtime,
// timing checks), so this one is used by the formal jobs instead. Simultaneous access to the
// same address from both ports is left to the solver (undefined), like on silicon.
module RM_IHPSG13_2P_64x32_c2 (
    input A_CLK, input A_MEN, input A_WEN, input A_REN, input [5:0] A_ADDR,
    input [31:0] A_DIN, input A_DLY, output reg [31:0] A_DOUT,
    input B_CLK, input B_MEN, input B_WEN, input B_REN, input [5:0] B_ADDR,
    input [31:0] B_DIN, input B_DLY, output reg [31:0] B_DOUT
);
    reg [31:0] mem [0:63];
    (* anyseq *) wire [31:0] f_collide;
    wire coll_a = A_MEN && B_MEN && B_WEN && A_ADDR == B_ADDR;
    wire coll_b = A_MEN && A_WEN && B_MEN && A_ADDR == B_ADDR;
    // single clock in this design: both ports in one block
    always @(posedge A_CLK) begin
        if (A_MEN && A_WEN) begin
            mem[A_ADDR] <= A_DIN;
            if (A_REN) A_DOUT <= A_DIN;
        end else if (A_MEN && A_REN) A_DOUT <= coll_a ? f_collide : mem[A_ADDR];
        if (B_MEN && B_WEN) begin
            mem[B_ADDR] <= B_DIN;
            if (B_REN) B_DOUT <= B_DIN;
        end else if (B_MEN && B_REN) B_DOUT <= coll_b ? f_collide : mem[B_ADDR];
    end
    wire _unused = &{1'b0, A_DLY, B_DLY, B_CLK};
endmodule
