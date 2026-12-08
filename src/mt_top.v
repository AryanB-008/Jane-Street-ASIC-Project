// mt_top: Metronome chip top (everything inside the Tiny Tapeout wrapper).
//
// Pins:
//   ui_in[0] SPI SCK, ui_in[1] SPI CS_n, ui_in[2] SPI MOSI, uo_out[7] SPI MISO
//   GPIO bit -> pad: 0..6 = uo_out[0..6], 7..14 = uio[0..7], 15..19 = ui_in[3..7] (input only)
// GPIO_IN reads the synchronized pad inputs (uio_in, ui_in[7:3]); for the output-only pads
// uo_out[6:0] it reads back the driven value.
`default_nettype none
module mt_top #(
    parameter IAW = 10,
    parameter DAW = 10
) (
    input  wire       clk,
    input  wire       rst_n,
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe
);
    // ---------------------------------------------------------------- core
    wire             imem_en, dmem_en, dmem_we;
    wire [IAW-1:0]   imem_addr;
    wire [DAW-1:0]   dmem_addr;
    wire [31:0]      imem_rdata, dmem_rdata, dmem_wdata;
    wire [3:0]       dmem_wmask;
    wire             mmio_valid, mmio_we, mmio_ready;
    wire [15:0]      mmio_addr;
    wire [31:0]      mmio_wdata, mmio_rdata, now;
    wire [3:0]       mmio_wmask, thr_start, running;
    wire [4*IAW-1:0] start_pc, dbg_pc;
    wire [11:0]      status;
    wire             busy;
    wire             dbg_run_we, dbg_rf_req, dbg_rf_we, dbg_rf_done;
    wire [3:0]       dbg_run_mask, dbg_step, dbg_pc_we, dbg_rf_idx;
    wire [IAW-1:0]   dbg_pc_wdata;
    wire [1:0]       dbg_rf_hart;
    wire [31:0]      dbg_rf_wdata, dbg_rf_rdata;

    /* verilator lint_off PINCONNECTEMPTY */
    mt_core #(.IAW(IAW), .DAW(DAW)) u_core (
        .clk(clk), .rst_n(rst_n),
        .imem_en(imem_en), .imem_addr(imem_addr), .imem_rdata(imem_rdata),
        .dmem_en(dmem_en), .dmem_we(dmem_we), .dmem_wmask(dmem_wmask), .dmem_addr(dmem_addr),
        .dmem_wdata(dmem_wdata), .dmem_rdata(dmem_rdata),
        .mmio_valid(mmio_valid), .mmio_we(mmio_we), .mmio_addr(mmio_addr),
        .mmio_wdata(mmio_wdata), .mmio_wmask(mmio_wmask), .mmio_rdata(mmio_rdata),
        .mmio_ready(mmio_ready), .now(now),
        .thr_start(thr_start), .start_pc(start_pc), .running(running), .status(status),
        .busy(busy),
        .dbg_run_we(dbg_run_we), .dbg_run_mask(dbg_run_mask), .dbg_step(dbg_step),
        .dbg_pc_we(dbg_pc_we), .dbg_pc_wdata(dbg_pc_wdata), .dbg_pc(dbg_pc),
        .dbg_rf_req(dbg_rf_req), .dbg_rf_we(dbg_rf_we), .dbg_rf_hart(dbg_rf_hart),
        .dbg_rf_idx(dbg_rf_idx), .dbg_rf_wdata(dbg_rf_wdata), .dbg_rf_done(dbg_rf_done),
        .dbg_rf_rdata(dbg_rf_rdata),
        .tr_valid(), .tr_hart(), .tr_pc(), .tr_insn(), .tr_rd(), .tr_rd_wdata(),
        .tr_mem_addr(), .tr_mem_wmask(), .tr_mem_wdata(), .tr_trap()
    );
    /* verilator lint_on PINCONNECTEMPTY */

    // ---------------------------------------------------------------- SPI load / debug
    wire        spi_req, spi_we, spi_dmem;
    /* verilator lint_off UNUSEDSIGNAL */   // the 4 KB memories use only the low address bits
    wire [11:0] spi_addr;
    /* verilator lint_on UNUSEDSIGNAL */
    wire [3:0]  spi_wmask;
    wire [31:0] spi_wdata;
    wire        spi_miso;
    // Memories belong to the SPI port only when nothing can run: no running thread and an
    // empty pipeline.
    wire        mem_ok = running == 4'd0 & ~busy;

    mt_spi_dbg #(.IAW(IAW)) u_spi (
        .clk(clk), .rst_n(rst_n), .sck(ui_in[0]), .cs_n(ui_in[1]), .mosi(ui_in[2]),
        .miso(spi_miso),
        .mem_ok(mem_ok), .mem_req(spi_req), .mem_we(spi_we), .mem_dmem(spi_dmem),
        .mem_addr(spi_addr), .mem_wmask(spi_wmask), .mem_wdata(spi_wdata),
        .imem_rdata(imem_rdata), .dmem_rdata(dmem_rdata),
        .running(running), .status(status), .dbg_pc(dbg_pc),
        .dbg_run_we(dbg_run_we), .dbg_run_mask(dbg_run_mask), .dbg_step(dbg_step),
        .dbg_pc_we(dbg_pc_we), .dbg_pc_wdata(dbg_pc_wdata),
        .dbg_rf_req(dbg_rf_req), .dbg_rf_we(dbg_rf_we), .dbg_rf_hart(dbg_rf_hart),
        .dbg_rf_idx(dbg_rf_idx), .dbg_rf_wdata(dbg_rf_wdata), .dbg_rf_done(dbg_rf_done),
        .dbg_rf_rdata(dbg_rf_rdata)
    );

    // ---------------------------------------------------------------- memories
    wire spi_i = spi_req & ~spi_dmem;
    wire spi_d = spi_req & spi_dmem;

    mt_sram #(.AW(IAW)) u_imem (
        .clk(clk), .en(spi_i | imem_en), .we(spi_i & spi_we), .wmask(spi_wmask),
        .addr(spi_i ? spi_addr[IAW-1:0] : imem_addr), .wdata(spi_wdata), .rdata(imem_rdata)
    );
    mt_sram #(.AW(DAW)) u_dmem (
        .clk(clk), .en(spi_d | dmem_en), .we(spi_d ? spi_we : dmem_we),
        .wmask(spi_d ? spi_wmask : dmem_wmask), .addr(spi_d ? spi_addr[DAW-1:0] : dmem_addr),
        .wdata(spi_d ? spi_wdata : dmem_wdata), .rdata(dmem_rdata)
    );

    // ---------------------------------------------------------------- MMIO and pins
    /* verilator lint_off UNUSEDSIGNAL */   // bits 19:15 map to input-only pads
    wire [19:0] gpio_out;
    /* verilator lint_on UNUSEDSIGNAL */
    wire [7:0]  gpio_oe;
    reg  [12:0] in_s1, in_s2;           // {ui_in[7:3], uio_in[7:0]}, two-flop synchronizer
    always @(posedge clk) begin
        if (!rst_n) begin
            in_s1 <= 13'd0;
            in_s2 <= 13'd0;
        end else begin
            in_s1 <= {ui_in[7:3], uio_in};
            in_s2 <= in_s1;
        end
    end
    wire [19:0] gpio_in = {in_s2, gpio_out[6:0]};

    mt_mmio #(.IAW(IAW)) u_mmio (
        .clk(clk), .rst_n(rst_n), .valid(mmio_valid), .we(mmio_we), .addr(mmio_addr),
        .wdata(mmio_wdata), .wmask(mmio_wmask), .rdata(mmio_rdata), .ready(mmio_ready),
        .thr_start(thr_start), .start_pc(start_pc), .running(running), .now(now),
        .gpio_out(gpio_out), .gpio_oe(gpio_oe), .gpio_in(gpio_in)
    );

    assign uo_out  = {spi_miso, gpio_out[6:0]};
    assign uio_out = gpio_out[14:7];
    assign uio_oe  = gpio_oe;
endmodule
