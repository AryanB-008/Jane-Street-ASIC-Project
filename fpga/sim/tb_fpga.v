`default_nettype none
`timescale 1ns / 1ps
// Testbench for the Boolean Board wrapper (fpga/mt_fpga_top.v) with simulation stand-ins for
// the Xilinx primitives (xilinx_stubs.v). `clk100` is driven at the chip clock rate (the
// MMCM stub passes it through), so one tb clock = one chip clock.
module tb_fpga ();
`ifndef NO_WAVES
    initial begin
        $dumpfile("tb_fpga.fst");
        $dumpvars(0, tb_fpga);
        #1;
    end
`endif
    reg        clk100;
    reg        btn_rst;
    reg  [3:0] sw;
    reg        uart_rxd;
    reg        pmod_ja7_i;
    reg  [7:0] jc_drv;                      // what the "outside world" drives on Pmod JC
    reg  [7:0] jc_en;                       // per pin: 1 = the testbench drives it
    wire [15:0] led;
    wire        uart_txd;
    wire [6:0]  pmod_ja_o;
    wire [7:0]  pmod_jc;

    genvar g;
    generate
        for (g = 0; g < 8; g = g + 1) begin : g_jc
            assign pmod_jc[g] = jc_en[g] ? jc_drv[g] : 1'bz;
            pulldown (pmod_jc[g]);          // weak pull-down: an undriven pin reads 0
        end
    endgenerate

    // STRETCH = 10 (1024 cycles, longer than blink's 600-cycle half period) keeps the LED
    // checks short; BAUD as on the board.
    mt_fpga_top #(.CLK_MHZ(60), .BAUD(1_000_000), .STRETCH(10)) dut (
        .clk100(clk100), .btn_rst(btn_rst), .sw(sw), .led(led), .uart_rxd(uart_rxd),
        .uart_txd(uart_txd), .pmod_ja_o(pmod_ja_o), .pmod_ja7_i(pmod_ja7_i), .pmod_jc(pmod_jc)
    );
endmodule
