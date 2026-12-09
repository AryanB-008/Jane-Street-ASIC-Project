// riscv-formal wrapper for mt_core (Plan 1, Task 7).
// Thread 0 is checked against the RISC-V spec; threads 1..3 run whatever the solver feeds them.
// Every input is unconstrained except the assumptions below, each of which is a documented
// difference from plain RV32I or a limit of what riscv-formal can express.
module rvfi_wrapper (
    input clock,
    input reset,
    `RVFI_OUTPUTS
);
    (* keep *) `rvformal_rand_reg [31:0] imem_rdata;
    (* keep *) `rvformal_rand_reg [31:0] dmem_rdata;
    (* keep *) `rvformal_rand_reg [31:0] mmio_rdata;
    (* keep *) `rvformal_rand_reg        mmio_ready;
    (* keep *) `rvformal_rand_reg [31:0] now;
    (* keep *) `rvformal_rand_reg [3:0]  thr_start;
    (* keep *) `rvformal_rand_reg [39:0] start_pc;
    (* keep *) `rvformal_rand_reg        dbg_run_we;
    (* keep *) `rvformal_rand_reg [3:0]  dbg_run_mask;
    (* keep *) `rvformal_rand_reg [3:0]  dbg_step;
    (* keep *) `rvformal_rand_reg [3:0]  dbg_pc_we;
    (* keep *) `rvformal_rand_reg [9:0]  dbg_pc_wdata;
    (* keep *) `rvformal_rand_reg        dbg_rf_req;
    (* keep *) `rvformal_rand_reg        dbg_rf_we;
    (* keep *) `rvformal_rand_reg [1:0]  dbg_rf_hart;
    (* keep *) `rvformal_rand_reg [3:0]  dbg_rf_idx;
    (* keep *) `rvformal_rand_reg [31:0] dbg_rf_wdata;
    wire fv_tgt_access;

    mt_core #(.IAW(10), .DAW(10)) uut (
        .clk(clock), .rst_n(!reset),
        .imem_en(), .imem_addr(), .imem_rdata(imem_rdata),
        .dmem_en(), .dmem_we(), .dmem_wmask(), .dmem_addr(), .dmem_wdata(),
        .dmem_rdata(dmem_rdata),
        .mmio_valid(), .mmio_we(), .mmio_addr(), .mmio_wdata(), .mmio_wmask(),
        .mmio_rdata(mmio_rdata), .mmio_ready(mmio_ready), .now(now),
        .thr_start(thr_start), .start_pc(start_pc), .running(), .status(), .busy(),
        .dbg_run_we(dbg_run_we), .dbg_run_mask(dbg_run_mask), .dbg_step(dbg_step),
        .dbg_pc_we(dbg_pc_we), .dbg_pc_wdata(dbg_pc_wdata), .dbg_pc(),
        .dbg_rf_req(dbg_rf_req), .dbg_rf_we(dbg_rf_we), .dbg_rf_hart(dbg_rf_hart),
        .dbg_rf_idx(dbg_rf_idx), .dbg_rf_wdata(dbg_rf_wdata), .dbg_rf_done(),
        .dbg_rf_rdata(),
        .tr_valid(), .tr_hart(), .tr_pc(), .tr_insn(), .tr_rd(), .tr_rd_wdata(),
        .tr_mem_addr(), .tr_mem_wmask(), .tr_mem_wdata(), .tr_trap(),
        `RVFI_CONN32,
        .fv_tgt_access(fv_tgt_access)
    );

    // (1) RV32E: thread 0 only uses x0..x15. (The core traps x16..x31 as illegal; that is
    //     covered by the directed lockstep tests, while riscv-formal only knows RV32I.)
    wire [6:0] opc = rvfi_insn[6:0];
    wire uses_rd  = opc == 7'h33 || opc == 7'h13 || opc == 7'h03 || opc == 7'h67 ||
                    opc == 7'h37 || opc == 7'h17 || opc == 7'h6F || opc == 7'h73;
    wire uses_rs1 = opc == 7'h33 || opc == 7'h13 || opc == 7'h03 || opc == 7'h67 ||
                    opc == 7'h23 || opc == 7'h63 || opc == 7'h73;
    wire uses_rs2 = opc == 7'h33 || opc == 7'h23 || opc == 7'h63;
    wire hi_reg   = (uses_rd && rvfi_insn[11]) || (uses_rs1 && rvfi_insn[19]) ||
                    (uses_rs2 && rvfi_insn[24]);
    always @* if (!reset && rvfi_valid) assume(!hi_reg);

    // (2) Metronome faults on a jump/branch whose target (or pc+4) is outside IMEM, at the
    //     jump itself, because PCs only hold IMEM addresses. RISC-V would fault on the next
    //     fetch instead. That single case is excluded here and checked against the ISS.
    always @* if (!reset && rvfi_valid) assume(!(rvfi_trap && fv_tgt_access));

    // (3) Debug register writes into thread 0 would change its registers behind the back of
    //     the RVFI trace (riscv-formal's register check has no notion of that). Writes into
    //     threads 1..3 stay unconstrained, which also exercises isolation.
    always @* if (!reset && dbg_rf_req && dbg_rf_we) assume(dbg_rf_hart != 2'd0);
endmodule

// Physical memory attributes: which addresses may be executed, read and written.
// Matches the core: IMEM (fetch only), DMEM and the MMIO window (read/write), nothing else.
module mt_pma (
    input  [31:0] address,
    input  [1:0]  log2len,
    output        X,
    output        R,
    output        W
);
    wire imem = address < 32'h0000_1000;
    wire dmem = address >= 32'h1000_0000 && address < 32'h1000_1000;
    wire mmio = address >= 32'h2000_0000 && address < 32'h2001_0000;
    assign X = imem;
    assign R = dmem || mmio;
    assign W = dmem || mmio;
    wire _unused = &{1'b0, log2len};
endmodule
