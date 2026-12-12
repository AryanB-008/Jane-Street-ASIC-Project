`default_nettype none
`timescale 1ns / 1ps
// Architecture-test bench (riscv-arch-test / ACT4): the unchanged mt_core and mt_periph from
// src/, with IMEM and DMEM as plain behavioural memories of 2^IAW / 2^DAW words (256 KB IMEM,
// 64 KB DMEM by default). The arch tests do not fit in the chip's 4 KB memories, and mt_core is
// parameterized by IAW/DAW, so only this bench differs from the chip; src/ is not touched.
// The memories follow mt_sram exactly: synchronous read (data from the next cycle on, held
// until the next read), byte-masked write that does not change the read data.
//
// Plusargs:
//   +IMEM=<hex> +DMEM=<hex>  $readmemh images (one 32-bit word per line)
//   +OUT=<file>               DMEM is written here ($writememh) when the run ends
//   +TOHOST=<word index>      HTIF tohost of an ACT signature ELF (Sail macros): it ends in an
//                             endless loop storing 1 (pass) or 3 (fail) there and 0 in the next
//                             word, not in ebreak; stop on that. Other stores there are
//                             characters (printed like the console).
//   +MAX_CYCLES=<n>           give up after n cycles (default 5,000,000)
// Thread 0 starts at PC 0. The run ends when thread 0 stops (ebreak or fault) and the pipeline
// is empty. A store to MMIO 0x2000_0F00 prints its low byte (the ACT console).
// Prints one line: "RESULT status=<thread 0 status> pc=<hex> cycles=<n> stop=<halt|tohost|timeout>".
module tb_arch;
    parameter IAW = 16;
    parameter DAW = 14;

    reg         clk = 0;
    reg         rst_n = 0;
    reg  [3:0]  tb_start = 0;
    always #5 clk = ~clk;

    wire             imem_en, dmem_en, dmem_we;
    wire [IAW-1:0]   imem_addr;
    wire [DAW-1:0]   dmem_addr;
    wire [31:0]      dmem_wdata;
    reg  [31:0]      imem_rdata, dmem_rdata;
    wire [3:0]       dmem_wmask;
    wire             mmio_valid, mmio_we, mmio_ready;
    wire [15:0]      mmio_addr;
    wire [31:0]      mmio_wdata, mmio_rdata, now;
    wire [3:0]       mmio_wmask, thr_start, running;
    wire [4*IAW-1:0] start_pc;
    wire [11:0]      status;
    wire             busy;

    mt_core #(.IAW(IAW), .DAW(DAW)) u_core (
        .clk(clk), .rst_n(rst_n),
        .imem_en(imem_en), .imem_addr(imem_addr), .imem_rdata(imem_rdata),
        .dmem_en(dmem_en), .dmem_we(dmem_we), .dmem_wmask(dmem_wmask), .dmem_addr(dmem_addr),
        .dmem_wdata(dmem_wdata), .dmem_rdata(dmem_rdata),
        .mmio_valid(mmio_valid), .mmio_we(mmio_we), .mmio_addr(mmio_addr),
        .mmio_wdata(mmio_wdata), .mmio_wmask(mmio_wmask), .mmio_rdata(mmio_rdata),
        .mmio_ready(mmio_ready), .now(now),
        .thr_start(thr_start | tb_start), .start_pc(start_pc), .running(running),
        .status(status), .busy(busy),
        .dbg_run_we(1'b0), .dbg_run_mask(4'd0), .dbg_step(4'd0), .dbg_pc_we(4'd0),
        .dbg_pc_wdata({IAW{1'b0}}), .dbg_pc(), .dbg_rf_req(1'b0), .dbg_rf_we(1'b0),
        .dbg_rf_hart(2'd0), .dbg_rf_idx(4'd0), .dbg_rf_wdata(32'd0), .dbg_rf_done(),
        .dbg_rf_rdata(),
        .tr_valid(), .tr_hart(), .tr_pc(), .tr_insn(), .tr_rd(), .tr_rd_wdata(),
        .tr_mem_addr(), .tr_mem_wmask(), .tr_mem_wdata(), .tr_trap()
    );

    wire [14:0] pad_val;
    wire [7:0]  pad_oe;
    mt_periph #(.IAW(IAW)) u_periph (
        .clk(clk), .rst_n(rst_n), .valid(mmio_valid), .we(mmio_we), .addr(mmio_addr),
        .wdata(mmio_wdata), .wmask(mmio_wmask), .rdata(mmio_rdata), .ready(mmio_ready),
        .thr_start(thr_start), .start_pc(start_pc), .running(running), .now(now),
        .pins_in(20'd0), .pad_val(pad_val), .pad_oe(pad_oe)
    );

    // ---- memories (mt_sram behaviour) ----
    reg [31:0] imem [0:(1<<IAW)-1];
    reg [31:0] dmem [0:(1<<DAW)-1];
    wire [31:0] bm = {{8{dmem_wmask[3]}}, {8{dmem_wmask[2]}}, {8{dmem_wmask[1]}},
                      {8{dmem_wmask[0]}}};
    always @(posedge clk) begin
        if (imem_en) imem_rdata <= imem[imem_addr];
        if (dmem_en & dmem_we) dmem[dmem_addr] <= (dmem[dmem_addr] & ~bm) | (dmem_wdata & bm);
        else if (dmem_en)      dmem_rdata <= dmem[dmem_addr];
    end

    reg [8*1024-1:0] f_imem, f_dmem, f_out;     // paths up to 1024 characters
    integer max_cycles, tohost, cycles, i;

    // ---- console (and HTIF putchar on tohost) ----
    always @(posedge clk) begin
        if (rst_n & mmio_valid & mmio_we & mmio_ready & mmio_addr == 16'h0F00)
            $write("%c", mmio_wdata[7:0]);
        if (rst_n & dmem_en & dmem_we & tohost >= 0 & dmem_addr == tohost & dmem_wdata > 32'd3)
            $write("%c", dmem_wdata[7:0]);
    end

    // ---- run control ----
    reg [8*8-1:0] stop;
    initial begin
        if (!$value$plusargs("IMEM=%s", f_imem) || !$value$plusargs("DMEM=%s", f_dmem)
            || !$value$plusargs("OUT=%s", f_out)) begin
            $display("tb_arch: need +IMEM= +DMEM= +OUT=");
            $finish;
        end
        if (!$value$plusargs("MAX_CYCLES=%d", max_cycles)) max_cycles = 5000000;
        if (!$value$plusargs("TOHOST=%d", tohost)) tohost = -1;
        for (i = 0; i < (1 << IAW); i = i + 1) imem[i] = 32'd0;
        for (i = 0; i < (1 << DAW); i = i + 1) dmem[i] = 32'd0;
        $readmemh(f_imem, imem);
        $readmemh(f_dmem, dmem);
        // register file starts at zero, as in the lockstep bench (the core does not reset it)
        for (i = 0; i < 64; i = i + 1) u_core.u_rf.g_flops.rf[i] = 32'd0;
        repeat (3) @(posedge clk);
        @(negedge clk) rst_n = 1;
        @(negedge clk);
        @(negedge clk) tb_start = 4'b0001;
        @(negedge clk) tb_start = 4'b0000;
        cycles = 0;
        stop = "timeout";
        while (cycles < max_cycles) begin
            @(negedge clk);
            cycles = cycles + 1;
            if (status[2:0] != 3'd0 && !busy) begin
                stop = "halt";
                cycles = max_cycles;
            end else if (tohost >= 0 && (dmem[tohost] == 32'd1 || dmem[tohost] == 32'd3)
                         && dmem[tohost + 1] == 32'd0) begin
                stop = "tohost";
                cycles = max_cycles;
            end
        end
        $writememh(f_out, dmem);
        $display("RESULT status=%0d pc=%h cycles=%0d stop=%0s", status[2:0],
                 {u_core.pc[0], 2'b00}, now, stop);
        $finish;
    end
endmodule
