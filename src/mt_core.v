// mt_core: 4-thread barrel RV32E core.
//
// Pipeline (one thread per stage per cycle, threads in fixed round-robin):
//   F  cycle c   : thread h = c % 4 fetches if RUNNING (IMEM read issued)
//   D  cycle c+1 : instruction arrives from IMEM; register file read issued
//   X  cycle c+2 : decode, ALU, branch/jump target, all fault checks, DMEM access issued
//   W  cycle c+3 : load data / MMIO access; commit (register, PC, status) or replay
// A thread's next fetch (c+4) comes after its W, so there are no hazards and no forwarding.
// Timing rules and fault semantics must match model/metronome/iss.py exactly.
`default_nettype none
module mt_core #(
    parameter IAW = 10,                 // IMEM word-address width (4 KB at 10)
    parameter DAW = 10                  // DMEM word-address width
) (
    input  wire             clk,
    input  wire             rst_n,
    // instruction memory (synchronous read)
    output wire             imem_en,
    output wire [IAW-1:0]   imem_addr,
    input  wire [31:0]      imem_rdata,
    // data memory (synchronous, single port; accessed in X)
    output wire             dmem_en,
    output wire             dmem_we,
    output wire [3:0]       dmem_wmask,
    output wire [DAW-1:0]   dmem_addr,
    output wire [31:0]      dmem_wdata,
    input  wire [31:0]      dmem_rdata,
    // memory-mapped I/O (accessed in W; ready=0 -> replay)
    output wire             mmio_valid,
    output wire             mmio_we,
    output wire [15:0]      mmio_addr,
    output wire [31:0]      mmio_wdata,
    output wire [3:0]       mmio_wmask,
    input  wire [31:0]      mmio_rdata,
    input  wire             mmio_ready,
    input  wire [31:0]      now,
    // thread control
    input  wire [3:0]       thr_start,       // start these threads (if not running) at start_pc
    input  wire [4*IAW-1:0] start_pc,        // word index per thread
    output wire [3:0]       running,
    output wire [11:0]      status,          // 3 bits per thread
    output wire             busy,            // an instruction is in the pipeline
    // debug (from the SPI port)
    input  wire             dbg_run_we,      // run mask write: 1 = run, 0 = halt
    input  wire [3:0]       dbg_run_mask,
    input  wire [3:0]       dbg_step,        // pulse: one instruction on a HALTED thread
    input  wire [3:0]       dbg_pc_we,       // write PC of a stopped thread
    input  wire [IAW-1:0]   dbg_pc_wdata,
    output wire [4*IAW-1:0] dbg_pc,
    input  wire             dbg_rf_req,      // pulse: register access, done pulses later
    input  wire             dbg_rf_we,
    input  wire [1:0]       dbg_rf_hart,
    input  wire [3:0]       dbg_rf_idx,
    input  wire [31:0]      dbg_rf_wdata,
    output reg              dbg_rf_done,
    output wire [31:0]      dbg_rf_rdata,
    // retirement trace (one record per committed or trapped instruction)
    output wire             tr_valid,
    output wire [1:0]       tr_hart,
    output wire [31:0]      tr_pc,
    output wire [31:0]      tr_insn,
    output wire [3:0]       tr_rd,
    output wire [31:0]      tr_rd_wdata,
    output wire [31:0]      tr_mem_addr,
    output wire [3:0]       tr_mem_wmask,
    output wire [31:0]      tr_mem_wdata,
    output wire             tr_trap
`ifdef RISCV_FORMAL
    ,`RVFI_OUTPUTS
    ,output reg             fv_tgt_access   // W: fault is a jump/branch/next-PC outside IMEM
`endif
);
    localparam [2:0] S_RUNNING = 3'd0, S_HALTED = 3'd1, S_EBREAK = 3'd2,
                     S_ILLEGAL = 3'd3, S_MISALIGNED = 3'd4, S_ACCESS = 3'd5;

    // ---------------------------------------------------------------- thread state
    reg [1:0]     slot;
    reg [IAW-1:0] pc   [0:3];
    reg [2:0]     stat [0:3];

    genvar g;
    generate
        for (g = 0; g < 4; g = g + 1) begin : g_thr
            assign running[g] = stat[g] == S_RUNNING;
            assign status[3*g +: 3] = stat[g];
            assign dbg_pc[g*IAW +: IAW] = pc[g];
        end
    endgenerate

    // ---------------------------------------------------------------- F
    // A HALTED thread with a pending single step fetches once.
    reg  [3:0] step_pend;
    wire f_step  = stat[slot] == S_HALTED & step_pend[slot];
    wire f_fetch = stat[slot] == S_RUNNING | f_step;
    assign imem_en   = f_fetch;
    assign imem_addr = pc[slot];

    // ---------------------------------------------------------------- D
    reg           d_valid;
    reg [1:0]     d_hart;
    reg [IAW-1:0] d_pc;
    wire [31:0]   d_insn = imem_rdata;

    wire [31:0] x_rs1, x_rs2;
    wire        w_rf_we;
    wire [31:0] w_rf_wdata;
    reg  [1:0]  w_hart;
    reg  [31:0] w_insn;

    // Debug register access borrows read port 1 in a cycle with no instruction in D, and the
    // write port in a cycle with no register write in W, so running threads never notice.
    reg        rf_pend, rf_pend_we;
    reg [1:0]  rf_pend_hart;
    reg [3:0]  rf_pend_idx;
    reg [31:0] rf_pend_wdata;
    // Register write stage: the write port is registered, so an entry changes one cycle after W.
    // This takes the write-data fanout to 64 words (~3 ns) out of the load path. No forwarding
    // is needed: a thread that commits in cycle c fetches in c+1 and its next register read is
    // sampled at the end of c+2, while the entry changes at the end of c+1.
    reg         wb_en;
    reg  [1:0]  wb_hart;
    reg  [3:0]  wb_idx;
    reg  [31:0] wb_data;
    // a debug read of a stopped thread waits for that thread's last write to land
    wire       rf_dbg_haz = wb_en & wb_hart == rf_pend_hart & wb_idx == rf_pend_idx &
                            stat[rf_pend_hart] != S_RUNNING;
    wire       rf_dbg_rd = rf_pend & ~rf_pend_we & ~d_valid & ~rf_dbg_haz;
    // a debug write also waits for an empty D stage, so an SRAM entry is never read (by the
    // instruction in D) and written in the same cycle
    wire       rf_dbg_wr = rf_pend & rf_pend_we & ~w_rf_we & ~d_valid;

    wire       rf_wen   = w_rf_we | rf_dbg_wr;
    wire [1:0] rf_whart = rf_dbg_wr ? rf_pend_hart : w_hart;
    wire [3:0] rf_widx  = rf_dbg_wr ? rf_pend_idx : w_insn[10:7];

    mt_regfile u_rf (
        .clk(clk),
        .r_hart(rf_dbg_rd ? rf_pend_hart : d_hart),
        .r_idx1(rf_dbg_rd ? rf_pend_idx : d_insn[18:15]), .r_idx2(d_insn[23:20]),
        .r_data1(x_rs1), .r_data2(x_rs2),
        .w_en(wb_en), .w_hart(wb_hart), .w_idx(wb_idx), .w_data(wb_data)
    );
    always @(posedge clk) begin
        wb_en   <= rst_n & rf_wen;
        wb_hart <= rf_whart;
        wb_idx  <= rf_widx;
        wb_data <= rf_dbg_wr ? rf_pend_wdata : w_rf_wdata;
    end
    assign dbg_rf_rdata = x_rs1;      // valid while dbg_rf_done is high after a read

    // ---------------------------------------------------------------- X
    reg           x_valid;
    reg [1:0]     x_hart;
    reg [IAW-1:0] x_pc;
    reg [31:0]    x_insn;

    wire        illegal, op_lui, op_auipc, op_jal, op_jalr, op_branch, op_load, op_store;
    wire        op_alu, op_csr, op_ebreak, alu_imm, csr_hartid, writes_rd;
    wire [3:0]  alu_op;
    wire [31:0] imm;
    mt_decode u_dec (
        .insn(x_insn), .illegal(illegal), .op_lui(op_lui), .op_auipc(op_auipc),
        .op_jal(op_jal), .op_jalr(op_jalr), .op_branch(op_branch), .op_load(op_load),
        .op_store(op_store), .op_alu(op_alu), .op_csr(op_csr), .op_ebreak(op_ebreak),
        .alu_imm(alu_imm), .alu_op(alu_op), .csr_hartid(csr_hartid), .writes_rd(writes_rd),
        .imm(imm)
    );

    wire [31:0] x_pc32 = {{(30-IAW){1'b0}}, x_pc, 2'b00};
    wire [31:0] alu_y;
    mt_alu u_alu (.op(op_alu ? alu_op : 4'd0), .a(x_rs1), .b(alu_imm | ~op_alu ? imm : x_rs2),
                  .y(alu_y));

    wire [31:0] pc_plus4 = x_pc32 + 32'd4;
    wire [31:0] pc_imm   = x_pc32 + imm;
    wire [2:0]  f3       = x_insn[14:12];

    // branch condition
    wire        eq    = x_rs1 == x_rs2;
    wire        ltu   = x_rs1 < x_rs2;
    wire        lt    = (x_rs1[31] ^ x_rs2[31]) ? x_rs1[31] : ltu;
    reg         taken;
    always @(*) begin
        case (f3)
            3'd0: taken = eq;
            3'd1: taken = ~eq;
            3'd4: taken = lt;
            3'd5: taken = ~lt;
            3'd6: taken = ltu;
            default: taken = ~ltu;      // 7: bgeu
        endcase
    end

    // next PC
    /* verilator lint_off UNUSEDSIGNAL */   // bit 0 is always 0 (jalr clears it)
    reg [31:0] next_pc;
    /* verilator lint_on UNUSEDSIGNAL */
    always @(*) begin
        if (op_jal | (op_branch & taken)) next_pc = pc_imm;
        else if (op_jalr)                 next_pc = {alu_y[31:1], 1'b0};
        else if (op_ebreak)               next_pc = x_pc32;
        else                              next_pc = pc_plus4;
    end

    // memory access: address = rs1 + imm, on its own adder. The ALU gives the same value, but
    // through its operation select, which made the SRAM enables the slowest path in X.
    wire        mem_op   = op_load | op_store;
    wire [31:0] maddr    = x_rs1 + {{20{x_insn[31]}}, x_insn[31:25],
                                    op_store ? x_insn[11:7] : x_insn[24:20]};
    wire        mis_data = (f3[1:0] == 2'd1 & maddr[0]) | (f3[1:0] == 2'd2 & maddr[1:0] != 2'd0);
    wire        in_dmem  = maddr[31:28] == 4'h1 & maddr[27:DAW+2] == {(26-DAW){1'b0}};
    wire        in_mmio  = maddr[31:16] == 16'h2000;
    wire        mis_tgt  = next_pc[1];
    wire        acc_tgt  = next_pc[31:IAW+2] != {(30-IAW){1'b0}};

    reg [2:0] fault;
    always @(*) begin
        if (illegal)                           fault = S_ILLEGAL;
        else if (mem_op & mis_data)            fault = S_MISALIGNED;
        else if (mem_op & ~(in_dmem|in_mmio))  fault = S_ACCESS;
        else if (mis_tgt)                      fault = S_MISALIGNED;
        else if (acc_tgt)                      fault = S_ACCESS;
        else                                   fault = S_RUNNING;   // 0: no fault
    end

    // store data and byte mask aligned to the word
    reg [3:0] smask;
    always @(*) begin
        case (f3[1:0])
            2'd0:    smask = 4'b0001 << maddr[1:0];
            2'd1:    smask = 4'b0011 << maddr[1:0];
            default: smask = 4'b1111;
        endcase
    end
    wire [31:0] sdata = x_rs2 << {maddr[1:0], 3'b000};
    wire [31:0] sbits = {{8{smask[3]}}, {8{smask[2]}}, {8{smask[1]}}, {8{smask[0]}}};

    // Timing: the SRAM enable must not wait for the jump-target checks (another adder deep).
    // A read has no side effect, so any load/store into DMEM may read; only the write is
    // gated, by the checks that can stop a store: illegal, misaligned address, or a store in
    // the last IMEM word (its pc+4 is outside IMEM). The data-region check is in_dmem itself.
    wire   x_pc_last  = &x_pc;
    assign dmem_en    = x_valid & mem_op & in_dmem;
    assign dmem_we    = op_store & ~illegal & ~mis_data & ~x_pc_last;
    assign dmem_wmask = smask;
    assign dmem_addr  = maddr[DAW+1:2];
    assign dmem_wdata = sdata;

    // X result (W may replace it with load data or NOW)
    reg [31:0] x_result;
    always @(*) begin
        if (op_lui)               x_result = imm;
        else if (op_auipc)        x_result = pc_imm;
        else if (op_jal | op_jalr) x_result = pc_plus4;
        else if (op_csr)          x_result = {30'd0, x_hart};   // mhartid; cycle/time in W
        else                      x_result = alu_y;
    end

    // ---------------------------------------------------------------- W
    reg           w_valid;
    reg [IAW-1:0] w_pc;
    reg [IAW-1:0] w_next_pc;
    reg [2:0]     w_fault;
    reg           w_ebreak;
    reg           w_writes;     // writes rd (rd may still be x0)
    reg           w_load;
    reg           w_store;
    reg           w_now;        // csr cycle/time: take NOW in W
    reg           w_mmio;
    reg [31:0]    w_result;
    reg [31:0]    w_maddr;
    reg [3:0]     w_smask;
    reg [31:0]    w_sdata;

    wire w_ok = w_valid & w_fault == 3'd0;
    assign mmio_valid = w_ok & w_mmio & (w_load | w_store);
    assign mmio_we    = w_store;
    assign mmio_addr  = w_maddr[15:0];
    assign mmio_wdata = w_sdata;
    assign mmio_wmask = w_smask;

    wire replay = mmio_valid & ~mmio_ready;
    wire commit = w_valid & ~replay;              // commits or traps
    wire w_good = commit & w_fault == 3'd0;

    // load data: select the bytes, then sign/zero extend
    wire [31:0] lraw   = w_mmio ? mmio_rdata : dmem_rdata;
    wire [31:0] lshift = lraw >> {w_maddr[1:0], 3'b000};
    wire [2:0]  wf3    = w_insn[14:12];
    reg  [31:0] ldata;
    always @(*) begin
        case (wf3)
            3'd0:    ldata = {{24{lshift[7]}}, lshift[7:0]};
            3'd1:    ldata = {{16{lshift[15]}}, lshift[15:0]};
            3'd4:    ldata = {24'd0, lshift[7:0]};
            3'd5:    ldata = {16'd0, lshift[15:0]};
            default: ldata = lshift;
        endcase
    end

    wire [3:0] w_rd = w_insn[10:7];
    assign w_rf_wdata = w_load ? ldata : w_now ? now : w_result;
    assign w_rf_we    = w_good & w_writes & w_rd != 4'd0;

    // ---------------------------------------------------------------- pipeline registers
    integer i;
    always @(posedge clk) begin
        if (!rst_n) begin
            slot    <= 2'd0;
            step_pend <= 4'd0;
            rf_pend <= 1'b0;
            dbg_rf_done <= 1'b0;
            d_valid <= 1'b0;
            x_valid <= 1'b0;
            w_valid <= 1'b0;
            for (i = 0; i < 4; i = i + 1) begin
                pc[i]   <= {IAW{1'b0}};
                stat[i] <= S_HALTED;
            end
        end else begin
            slot <= slot + 2'd1;
            // F -> D
            d_valid <= f_fetch;
            d_hart  <= slot;
            d_pc    <= pc[slot];
            // D -> X
            x_valid <= d_valid;
            x_hart  <= d_hart;
            x_pc    <= d_pc;
            x_insn  <= d_insn;
            // X -> W
            w_valid   <= x_valid;
            w_hart    <= x_hart;
            w_pc      <= x_pc;
            w_insn    <= x_insn;
            w_next_pc <= next_pc[IAW+1:2];
            w_fault   <= fault;
            w_ebreak  <= op_ebreak;
            w_writes  <= writes_rd;
            w_load    <= op_load;
            w_store   <= op_store;
            w_now     <= op_csr & ~csr_hartid;
            w_mmio    <= in_mmio;
            w_result  <= x_result;
            w_maddr   <= maddr;
            w_smask   <= smask;
            w_sdata   <= sdata & sbits;
            // debug: register access handshake
            // done the cycle after the grant: for a read, that is when the regfile output
            // holds the value (the next cycle's read overwrites it)
            dbg_rf_done  <= rf_dbg_rd | rf_dbg_wr;
            if (rf_dbg_rd | rf_dbg_wr) rf_pend <= 1'b0;
            if (dbg_rf_req) begin
                rf_pend       <= 1'b1;
                rf_pend_we    <= dbg_rf_we;
                rf_pend_hart  <= dbg_rf_hart;
                rf_pend_idx   <= dbg_rf_idx;
                rf_pend_wdata <= dbg_rf_wdata;
            end
            // debug: step, run/halt, PC write (before W below, so an ebreak or fault that
            // commits in the same cycle keeps its status)
            if (f_step) step_pend[slot] <= 1'b0;
            for (i = 0; i < 4; i = i + 1) begin
                if (dbg_step[i] && stat[i] == S_HALTED) step_pend[i] <= 1'b1;
                if (dbg_run_we) begin
                    if (dbg_run_mask[i] && stat[i] != S_RUNNING) begin
                        stat[i] <= S_RUNNING;
                        step_pend[i] <= 1'b0;
                    end else if (!dbg_run_mask[i] && stat[i] == S_RUNNING) begin
                        stat[i] <= S_HALTED;
                    end
                end
                if (dbg_pc_we[i] && stat[i] != S_RUNNING) pc[i] <= dbg_pc_wdata;
            end
            // W: commit
            if (w_good) begin
                pc[w_hart] <= w_next_pc;
                if (w_ebreak) stat[w_hart] <= S_EBREAK;
            end else if (commit) begin
                stat[w_hart] <= w_fault;          // trapped: PC stays on the instruction
            end
            // thread start (from THREAD_ENABLE): only threads that are not running
            for (i = 0; i < 4; i = i + 1)
                if (thr_start[i] && stat[i] != S_RUNNING) begin
                    pc[i]   <= start_pc[i*IAW +: IAW];
                    stat[i] <= S_RUNNING;
                end
        end
    end

    assign busy = d_valid | x_valid | w_valid | wb_en;

    // ---------------------------------------------------------------- trace
    wire w_mem = w_load | w_store;
    assign tr_valid     = commit;
    assign tr_hart      = w_hart;
    assign tr_pc        = {{(30-IAW){1'b0}}, w_pc, 2'b00};
    assign tr_insn      = w_insn;
    assign tr_trap      = w_fault != 3'd0;

`ifdef RISCV_FORMAL
    // ---------------------------------------------------------------- RVFI (formal only)
    // Thread 0's retirements, in the RISC-V Formal Interface format, for riscv-formal.
    // Threads 1..3 run too (unconstrained) but are not reported.
    reg [31:0] w_rs1, w_rs2;
    reg [63:0] order;
    reg        intr_pend;       // next thread-0 retirement follows a (re)start or PC write
    always @(posedge clk) begin
        w_rs1 <= x_rs1;
        w_rs2 <= x_rs2;
        // the ACCESS fault came from the next-PC check, not from the data address
        fv_tgt_access <= fault == S_ACCESS & ~(mem_op & ~(in_dmem | in_mmio));
        if (!rst_n) begin
            order <= 64'd0;
            intr_pend <= 1'b1;
        end else begin
            if (rvfi_valid) begin
                order <= order + 64'd1;
                intr_pend <= 1'b0;
            end
            if ((thr_start[0] && stat[0] != S_RUNNING) || (dbg_run_we && dbg_run_mask[0] &&
                stat[0] != S_RUNNING) || (dbg_pc_we[0] && stat[0] != S_RUNNING))
                intr_pend <= 1'b1;
        end
    end
    wire [6:0] w_opc     = w_insn[6:0];
    wire       uses_rs1  = ~(w_opc == 7'h37 | w_opc == 7'h17 | w_opc == 7'h6F |
                             w_opc == 7'h73 | w_opc == 7'h0F);
    wire       uses_rs2  = w_opc == 7'h63 | w_opc == 7'h23 | w_opc == 7'h33;
    wire       rv_ok     = w_good;

    assign rvfi_valid     = commit & w_hart == 2'd0;
    assign rvfi_order     = order;
    assign rvfi_insn      = w_insn;
    assign rvfi_trap      = tr_trap;
    assign rvfi_halt      = w_good & w_ebreak;
    assign rvfi_intr      = intr_pend;
    assign rvfi_mode      = 2'd3;
    assign rvfi_ixl       = 2'd1;
    // Source operands are reported even when the instruction traps: the spec needs them to
    // decide whether it should trap (e.g. a taken branch to a misaligned target).
    assign rvfi_rs1_addr  = uses_rs1 ? {1'b0, w_insn[18:15]} : 5'd0;
    assign rvfi_rs2_addr  = uses_rs2 ? {1'b0, w_insn[23:20]} : 5'd0;
    assign rvfi_rs1_rdata = (uses_rs1 & w_insn[18:15] != 4'd0) ? w_rs1 : 32'd0;
    assign rvfi_rs2_rdata = (uses_rs2 & w_insn[23:20] != 4'd0) ? w_rs2 : 32'd0;
    assign rvfi_rd_addr   = {1'b0, tr_rd};
    assign rvfi_rd_wdata  = tr_rd_wdata;
    assign rvfi_pc_rdata  = tr_pc;
    assign rvfi_pc_wdata  = rv_ok ? {{(30-IAW){1'b0}}, w_next_pc, 2'b00} : tr_pc;
    // memory: word-aligned address with byte masks (RISCV_FORMAL_ALIGNED_MEM)
    assign rvfi_mem_addr  = (rv_ok & (w_load | w_store)) ? {w_maddr[31:2], 2'b00} : 32'd0;
    assign rvfi_mem_rmask = (rv_ok & w_load) ? w_smask : 4'd0;
    assign rvfi_mem_wmask = tr_mem_wmask;
    assign rvfi_mem_rdata = (rv_ok & w_load) ? lraw : 32'd0;
    assign rvfi_mem_wdata = tr_mem_wdata;
`endif
    assign tr_rd        = (w_good & w_writes) ? w_rd : 4'd0;
    assign tr_rd_wdata  = (w_good & w_writes & w_rd != 4'd0) ? w_rf_wdata : 32'd0;
    assign tr_mem_addr  = (w_good & w_mem) ? w_maddr : 32'd0;
    assign tr_mem_wmask = (w_good & w_store) ? w_smask : 4'd0;
    assign tr_mem_wdata = (w_good & w_store) ? w_sdata : 32'd0;

`ifdef FORMAL
    // ---------------------------------------------------------------- formal properties
    // Thread isolation and slot timing (formal/isolation.sby). Not synthesized.
    reg f_past;
    initial f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    initial assume (!rst_n);

    integer f_h, f_r;
    always @(posedge clk) if (f_past && rst_n && $past(rst_n)) begin
        // pipeline stages hold the thread their slot says
        if (d_valid) assert (d_hart == slot - 2'd1);
        if (x_valid) assert (x_hart == slot - 2'd2);
        if (w_valid) assert (w_hart == slot - 2'd3);
        // a thread retires only in its own slot: W cycle = fetch cycle + 3
        if (tr_valid) assert (tr_hart == slot + 2'd1);
        for (f_h = 0; f_h < 4; f_h = f_h + 1) begin
            // only the thread's own retirement, its start, or debug aimed at it changes it
            if (pc[f_h] != $past(pc[f_h]))
                assert (($past(w_good) && $past(w_hart) == f_h) || $past(thr_start[f_h]) ||
                        $past(dbg_pc_we[f_h]));
            if (stat[f_h] != $past(stat[f_h]))
                assert (($past(commit) && $past(w_hart) == f_h) || $past(thr_start[f_h]) ||
                        $past(dbg_run_we));
        end
    end
    // register file writes go only to the retiring thread's rd, or to the register the debug
    // port asked for (mt_regfile proves an entry changes only when its own index is written)
    always @(*) if (rst_n && rf_wen && rf_widx != 4'd0)
        assert ((w_rf_we && rf_whart == w_hart && rf_widx == w_insn[10:7]) ||
                (rf_dbg_wr && rf_whart == rf_pend_hart && rf_widx == rf_pend_idx));
    // the memory address adder agrees with the ALU for every load and store
    always @(*) if (mem_op) assert (maddr == alu_y);
    // a debug write never lands on a running thread's register in the same cycle as that
    // thread's own write (the port is shared, the debug write waits)
    always @(*) if (rf_dbg_wr) assert (!w_rf_we);
    // the registered write is exactly the previous cycle's write request, and it never lands in
    // the cycle in which its own thread samples a register read (so no forwarding is needed)
    always @(posedge clk) if (f_past && rst_n && $past(rst_n)) begin
        assert (wb_en == $past(rf_wen));
        if (wb_en) assert (wb_hart == $past(rf_whart) && wb_idx == $past(rf_widx));
        if (wb_en && $past(w_rf_we) && d_valid) assert (d_hart != wb_hart);
    end
    // after reset the valid bits are clear and every thread is halted
    always @(posedge clk) if (f_past && rst_n && !$past(rst_n)) begin
        assert (!d_valid && !x_valid && !w_valid);
        assert (stat[0] == S_HALTED && stat[1] == S_HALTED && stat[2] == S_HALTED &&
                stat[3] == S_HALTED);
    end
`endif
endmodule
