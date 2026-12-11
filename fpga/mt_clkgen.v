// mt_clkgen: 100 MHz board oscillator -> chip clock, with one MMCM (Spartan-7).
//   VCO = 100 MHz * 9 = 900 MHz (inside 600..1200 MHz for the -1 speed grade)
//   CLKOUT0 = 900 / 15 = 60 MHz (the chip's target clock)
//   CLKOUT1 = 900 / 18 = 50 MHz (the chip's worst-case guaranteed clock; use it if Vivado
//             misses timing at 60 MHz)
// CLK_MHZ (60 or 50) picks which one drives the global clock buffer. The C programs assume
// MT_F_CLK = 60 MHz (sw/include/metronome.h): at 50 MHz every programmed time stretches by
// 6/5, which matters for baud rates, not for blink.
// `locked` is asynchronous to `clk`; mt_fpga_top synchronizes it into the reset.
`default_nettype none
module mt_clkgen #(
    parameter CLK_MHZ = 60
) (
    input  wire clk100,
    output wire clk,
    output wire locked
);
    wire fb, c60, c50;

    /* verilator lint_off PINCONNECTEMPTY */
    MMCME2_BASE #(
        .BANDWIDTH("OPTIMIZED"),
        .CLKIN1_PERIOD(10.0),
        .DIVCLK_DIVIDE(1),
        .CLKFBOUT_MULT_F(9.0),
        .CLKFBOUT_PHASE(0.0),
        .CLKOUT0_DIVIDE_F(15.0),
        .CLKOUT0_DUTY_CYCLE(0.5),
        .CLKOUT0_PHASE(0.0),
        .CLKOUT1_DIVIDE(18),
        .CLKOUT1_DUTY_CYCLE(0.5),
        .CLKOUT1_PHASE(0.0),
        .STARTUP_WAIT("FALSE")
    ) u_mmcm (
        .CLKIN1(clk100),
        .CLKFBIN(fb),
        .CLKFBOUT(fb),
        .CLKFBOUTB(),
        .CLKOUT0(c60),
        .CLKOUT0B(),
        .CLKOUT1(c50),
        .CLKOUT1B(),
        .CLKOUT2(), .CLKOUT2B(), .CLKOUT3(), .CLKOUT3B(),
        .CLKOUT4(), .CLKOUT5(), .CLKOUT6(),
        .LOCKED(locked),
        .PWRDWN(1'b0),
        .RST(1'b0)
    );
    /* verilator lint_on PINCONNECTEMPTY */

    generate
        if (CLK_MHZ == 60) begin : g_60
            BUFG u_bufg (.I(c60), .O(clk));
        end else if (CLK_MHZ == 50) begin : g_50
            BUFG u_bufg (.I(c50), .O(clk));
        end else begin : g_bad
            mt_clkgen_unsupported_CLK_MHZ u_bad ();   // fail elaboration
        end
    endgenerate
endmodule
