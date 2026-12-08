`default_nettype none
`timescale 1ns / 1ps
// Core-level bench: mt_core + IMEM/DMEM (IHP behavioural SRAM models) + mt_mmio.
// cocotb loads the memories and zeroes the register file through hierarchical access, and
// starts threads with tb_start (OR-ed with the MMIO THREAD_ENABLE starts).
module tb_core ();
    reg         clk = 0;
    reg         rst_n = 0;
    reg  [3:0]  tb_start = 0;
    reg  [19:0] gpio_in = 0;

    wire        imem_en, dmem_en, dmem_we;
    wire [9:0]  imem_addr, dmem_addr;
    wire [31:0] imem_rdata, dmem_rdata, dmem_wdata;
    wire [3:0]  dmem_wmask;
    wire        mmio_valid, mmio_we, mmio_ready;
    wire [15:0] mmio_addr;
    wire [31:0] mmio_wdata, mmio_rdata, now;
    wire [3:0]  mmio_wmask, thr_start, running;
    wire [39:0] start_pc;
    wire [11:0] status;
    wire [19:0] gpio_out;
    wire [7:0]  gpio_oe;

    wire        tr_valid, tr_trap;
    wire [1:0]  tr_hart;
    wire [31:0] tr_pc, tr_insn, tr_rd_wdata, tr_mem_addr, tr_mem_wdata;
    wire [3:0]  tr_rd, tr_mem_wmask;

    mt_core #(.IAW(10), .DAW(10)) u_core (
        .clk(clk), .rst_n(rst_n),
        .imem_en(imem_en), .imem_addr(imem_addr), .imem_rdata(imem_rdata),
        .dmem_en(dmem_en), .dmem_we(dmem_we), .dmem_wmask(dmem_wmask), .dmem_addr(dmem_addr),
        .dmem_wdata(dmem_wdata), .dmem_rdata(dmem_rdata),
        .mmio_valid(mmio_valid), .mmio_we(mmio_we), .mmio_addr(mmio_addr),
        .mmio_wdata(mmio_wdata), .mmio_wmask(mmio_wmask), .mmio_rdata(mmio_rdata),
        .mmio_ready(mmio_ready), .now(now),
        .thr_start(thr_start | tb_start), .start_pc(start_pc), .running(running),
        .status(status), .busy(),
        .dbg_run_we(1'b0), .dbg_run_mask(4'd0), .dbg_step(4'd0), .dbg_pc_we(4'd0),
        .dbg_pc_wdata(10'd0), .dbg_pc(), .dbg_rf_req(1'b0), .dbg_rf_we(1'b0),
        .dbg_rf_hart(2'd0), .dbg_rf_idx(4'd0), .dbg_rf_wdata(32'd0), .dbg_rf_done(),
        .dbg_rf_rdata(),
        .tr_valid(tr_valid), .tr_hart(tr_hart), .tr_pc(tr_pc), .tr_insn(tr_insn),
        .tr_rd(tr_rd), .tr_rd_wdata(tr_rd_wdata), .tr_mem_addr(tr_mem_addr),
        .tr_mem_wmask(tr_mem_wmask), .tr_mem_wdata(tr_mem_wdata), .tr_trap(tr_trap)
    );

    mt_sram #(.AW(10)) u_imem (.clk(clk), .en(imem_en), .we(1'b0), .wmask(4'd0),
                               .addr(imem_addr), .wdata(32'd0), .rdata(imem_rdata));
    mt_sram #(.AW(10)) u_dmem (.clk(clk), .en(dmem_en), .we(dmem_we), .wmask(dmem_wmask),
                               .addr(dmem_addr), .wdata(dmem_wdata), .rdata(dmem_rdata));

    mt_mmio #(.IAW(10)) u_mmio (
        .clk(clk), .rst_n(rst_n), .valid(mmio_valid), .we(mmio_we), .addr(mmio_addr),
        .wdata(mmio_wdata), .wmask(mmio_wmask), .rdata(mmio_rdata), .ready(mmio_ready),
        .thr_start(thr_start), .start_pc(start_pc), .running(running), .now(now),
        .gpio_out(gpio_out), .gpio_oe(gpio_oe), .gpio_in(gpio_in)
    );
endmodule
