// mt_periph: everything behind the core's MMIO port: thread control/GPIO/timebase (mt_mmio),
// the four timed ports (mt_ports) and the pin mux (mt_pinmux). Used by mt_top and, unchanged,
// by the core lockstep bench (test/tb_core.v).
//   MMIO window 0x2000_0000 + addr[15:0]: 0x1000..0x13FF -> ports, everything else -> mt_mmio.
`default_nettype none
module mt_periph #(
    parameter IAW = 10
) (
    input  wire             clk,
    input  wire             rst_n,
    // core MMIO (W stage)
    input  wire             valid,
    input  wire             we,
    input  wire [15:0]      addr,
    input  wire [31:0]      wdata,
    input  wire [3:0]       wmask,
    output wire [31:0]      rdata,
    output wire             ready,
    // thread control and time
    output wire [3:0]       thr_start,
    output wire [4*IAW-1:0] start_pc,
    input  wire [3:0]       running,
    output wire [31:0]      now,
    // pins
    /* verilator lint_off UNUSEDSIGNAL */   // bits 0..6 are output pads (read back internally)
    input  wire [19:0]      pins_in,     // synchronized pad levels
    /* verilator lint_on UNUSEDSIGNAL */
    output reg  [14:0]      pad_val,     // GPIO bits 0..14 -> uo_out[6:0], uio_out[7:0]
    output reg  [7:0]       pad_oe       // uio output enables
);
    wire        port_sel = addr[15:10] == 6'b000100;          // 0x1000..0x13FF
    wire [31:0] bm = {{8{wmask[3]}}, {8{wmask[2]}}, {8{wmask[1]}}, {8{wmask[0]}}};

    wire [31:0] mm_rdata, pt_rdata;
    wire        mm_ready, pt_ready;
    wire [19:0] gpio_out;
    wire [7:0]  gpio_oe;

    mt_mmio #(.IAW(IAW)) u_mmio (
        .clk(clk), .rst_n(rst_n), .valid(valid & ~port_sel), .we(we), .addr(addr),
        .wdata(wdata), .wmask(wmask), .rdata(mm_rdata), .ready(mm_ready),
        .thr_start(thr_start), .start_pc(start_pc), .running(running), .now(now),
        .gpio_out(gpio_out), .gpio_oe(gpio_oe), .gpio_in({pins_in[19:7], gpio_out[6:0]})
    );

    wire [14:0]  mux_val;               // pin mux output (internal pin levels)
    wire [7:0]   mux_oe;
    wire [3:0]   p_data, p_clk;
    wire [127:0] p_cfg;
    mt_ports u_ports (
        .clk(clk), .rst_n(rst_n), .now(now),
        .sel(valid & port_sel), .we(we), .addr(addr), .wdata(wdata & bm),
        .rdata(pt_rdata), .ready(pt_ready),
        .pins({pins_in[19:7], mux_val[6:0]}), .gpio_lo(gpio_out[6:0]),
        .data_out(p_data), .clk_out(p_clk), .cfg(p_cfg)
    );

    // The pin mux output is registered before the pads: every pin changes exactly one cycle
    // after its internal time (a constant delay), and the pads are driven straight from flops.
    // Ports reading back uo_out pins see the internal (pre-register) level.
    mt_pinmux u_pinmux (
        .gpio_out(gpio_out), .gpio_oe(gpio_oe), .data_out(p_data), .clk_out(p_clk),
        .cfg(p_cfg), .pad_val(mux_val), .pad_oe(mux_oe)
    );
    always @(posedge clk) begin
        if (!rst_n) begin
            pad_val <= 15'd0;
            pad_oe  <= 8'd0;
        end else begin
            pad_val <= mux_val;
            pad_oe  <= mux_oe;
        end
    end

    assign rdata = port_sel ? pt_rdata : mm_rdata;
    assign ready = port_sel ? pt_ready : mm_ready;
endmodule
