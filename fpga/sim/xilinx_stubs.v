// Simulation-only stand-ins for the three Xilinx primitives the wrapper uses, so the whole
// wrapper runs in Icarus without Vivado's unisim library. Never read by Vivado.
// - MMCME2_BASE: passes CLKIN1 straight to every CLKOUT (the testbench drives CLKIN1 at the
//   chip clock rate: tests count cycles, not nanoseconds) and raises LOCKED after 8 input
//   clocks. The real frequency plan is checked by Vivado (fpga/build.tcl reports clocks).
// - BUFG: a wire.  IOBUF: the usual tristate buffer (O always reads the pad).
`timescale 1ns / 1ps
`default_nettype none
module MMCME2_BASE #(
    parameter BANDWIDTH = "OPTIMIZED",
    parameter real CLKIN1_PERIOD = 10.0,
    parameter DIVCLK_DIVIDE = 1,
    parameter real CLKFBOUT_MULT_F = 5.0,
    parameter real CLKFBOUT_PHASE = 0.0,
    parameter real CLKOUT0_DIVIDE_F = 1.0,
    parameter real CLKOUT0_DUTY_CYCLE = 0.5,
    parameter real CLKOUT0_PHASE = 0.0,
    parameter CLKOUT1_DIVIDE = 1,
    parameter real CLKOUT1_DUTY_CYCLE = 0.5,
    parameter real CLKOUT1_PHASE = 0.0,
    parameter STARTUP_WAIT = "FALSE"
) (
    input  wire CLKIN1, CLKFBIN, PWRDWN, RST,
    output wire CLKFBOUT, CLKFBOUTB,
    output wire CLKOUT0, CLKOUT0B, CLKOUT1, CLKOUT1B, CLKOUT2, CLKOUT2B, CLKOUT3, CLKOUT3B,
    output wire CLKOUT4, CLKOUT5, CLKOUT6,
    output reg  LOCKED
);
    integer n = 0;
    initial LOCKED = 1'b0;
    always @(posedge CLKIN1) begin
        if (RST) begin
            n <= 0;
            LOCKED <= 1'b0;
        end else if (n < 8) begin
            n <= n + 1;
        end else begin
            LOCKED <= 1'b1;
        end
    end
    assign CLKFBOUT = CLKIN1, CLKFBOUTB = ~CLKIN1;
    assign CLKOUT0 = CLKIN1, CLKOUT0B = ~CLKIN1, CLKOUT1 = CLKIN1, CLKOUT1B = ~CLKIN1;
    assign CLKOUT2 = CLKIN1, CLKOUT2B = ~CLKIN1, CLKOUT3 = CLKIN1, CLKOUT3B = ~CLKIN1;
    assign CLKOUT4 = CLKIN1, CLKOUT5 = CLKIN1, CLKOUT6 = CLKIN1;
    wire _unused = &{CLKFBIN, PWRDWN, 1'b0};
endmodule

module BUFG (input wire I, output wire O);
    assign O = I;
endmodule

module IOBUF (input wire I, input wire T, output wire O, inout wire IO);
    assign IO = T ? 1'bz : I;
    assign O = IO;
endmodule
