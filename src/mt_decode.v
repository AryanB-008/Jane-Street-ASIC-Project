// mt_decode: combinational RV32E decoder (+ csrrs rd, cycle/time/mhartid, x0).
// Must agree with model/metronome/decode.py: anything not listed there is illegal,
// including register numbers >= 16 in a field the instruction uses.
`default_nettype none
module mt_decode (
    input  wire [31:0] insn,
    output reg         illegal,
    output wire        op_lui,
    output wire        op_auipc,
    output wire        op_jal,
    output wire        op_jalr,
    output wire        op_branch,
    output wire        op_load,
    output wire        op_store,
    output wire        op_alu,      // OP or OP-IMM
    output wire        op_csr,
    output wire        op_ebreak,
    output wire        alu_imm,     // ALU second operand is the immediate
    output wire [3:0]  alu_op,      // {sub/sra, funct3}
    output wire        csr_hartid,  // csr is mhartid (else cycle/time = NOW)
    output wire        writes_rd,
    output reg  [31:0] imm
);
    wire [6:0] opc = insn[6:0];
    wire [2:0] f3  = insn[14:12];
    wire [6:0] f7  = insn[31:25];
    wire       rd_hi = insn[11];       // rd >= 16 is not RV32E
    wire [4:0] rs15 = insn[19:15];
    wire       rs2_hi = insn[24];      // rs2 >= 16 is not RV32E
    wire [11:0] csr = insn[31:20];

    wire is_lui    = opc == 7'h37;
    wire is_auipc  = opc == 7'h17;
    wire is_jal    = opc == 7'h6F;
    wire is_jalr   = opc == 7'h67;
    wire is_branch = opc == 7'h63;
    wire is_load   = opc == 7'h03;
    wire is_store  = opc == 7'h23;
    wire is_opimm  = opc == 7'h13;
    wire is_op     = opc == 7'h33;
    wire is_fence  = opc == 7'h0F;
    wire is_system = opc == 7'h73;

    wire rd_ok  = ~rd_hi;
    wire rs1_ok = ~rs15[4];
    wire rs2_ok = ~rs2_hi;

    wire shift_imm = is_opimm & (f3 == 3'd1 || f3 == 3'd5);
    wire ebreak = insn == 32'h0010_0073;
    wire csr_known = csr == 12'hC00 || csr == 12'hC01 || csr == 12'hF14;
    wire csrrs_ok = is_system & f3 == 3'd2 & rs15 == 5'd0 & csr_known & rd_ok;

    always @(*) begin
        illegal = 1'b1;
        if (is_lui | is_auipc | is_jal)          illegal = ~rd_ok;
        else if (is_jalr)                        illegal = ~(f3 == 3'd0 & rd_ok & rs1_ok);
        else if (is_branch)                      illegal = ~(f3 != 3'd2 & f3 != 3'd3 & rs1_ok & rs2_ok);
        else if (is_load)                        illegal = ~((f3 == 3'd0 || f3 == 3'd1 || f3 == 3'd2 ||
                                                              f3 == 3'd4 || f3 == 3'd5) & rd_ok & rs1_ok);
        else if (is_store)                       illegal = ~(~f3[2] & f3 != 3'd3 & rs1_ok & rs2_ok);
        else if (is_opimm) begin
            if (f3 == 3'd1)                      illegal = ~(f7 == 7'h00 & rd_ok & rs1_ok);
            else if (f3 == 3'd5)                 illegal = ~((f7 == 7'h00 | f7 == 7'h20) & rd_ok & rs1_ok);
            else                                 illegal = ~(rd_ok & rs1_ok);
        end
        else if (is_op)                          illegal = ~((f7 == 7'h00 | (f7 == 7'h20 & (f3 == 3'd0 | f3 == 3'd5)))
                                                              & rd_ok & rs1_ok & rs2_ok);
        else if (is_fence)                       illegal = f3 != 3'd0;
        else if (is_system)                      illegal = ~(ebreak | csrrs_ok);
    end

    assign op_lui    = is_lui;
    assign op_auipc  = is_auipc;
    assign op_jal    = is_jal;
    assign op_jalr   = is_jalr;
    assign op_branch = is_branch;
    assign op_load   = is_load;
    assign op_store  = is_store;
    assign op_alu    = is_opimm | is_op;
    assign op_csr    = is_system & ~ebreak;
    assign op_ebreak = ebreak;
    assign alu_imm   = is_opimm;
    // bit 3 selects sub (OP f3=0) or arithmetic right shift (f3=5, OP or OP-IMM)
    assign alu_op    = {insn[30] & ((is_op & f3 == 3'd0) | f3 == 3'd5), f3};
    assign csr_hartid = csr == 12'hF14;
    assign writes_rd = is_lui | is_auipc | is_jal | is_jalr | is_load | is_opimm | is_op |
                       (is_system & ~ebreak);

    always @(*) begin
        case (1'b1)
            is_lui, is_auipc: imm = {insn[31:12], 12'd0};
            is_jal:           imm = {{12{insn[31]}}, insn[19:12], insn[20], insn[30:21], 1'b0};
            is_branch:        imm = {{20{insn[31]}}, insn[7], insn[30:25], insn[11:8], 1'b0};
            is_store:         imm = {{21{insn[31]}}, insn[30:25], insn[11:7]};
            shift_imm:        imm = {27'd0, insn[24:20]};   // shamt
            default:          imm = {{21{insn[31]}}, insn[30:20]};
        endcase
    end
endmodule
