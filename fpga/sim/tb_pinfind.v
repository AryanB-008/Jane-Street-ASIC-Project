`default_nettype none
`timescale 1ns / 1ps
// Testbench for the Pmod B pin finder (fpga/pinfind/mt_pinfind.v). A small clock divider
// (16 clocks per UART bit) keeps the simulation short. `jumper` picks what is wired to the
// probe pin: 0..7 = that candidate pin, 8 = nothing (pulled down), 9 = a foreign square wave.
module tb_pinfind ();
`ifndef NO_WAVES
    initial begin
        $dumpfile("tb_pinfind.fst");
        $dumpvars(0, tb_pinfind);
        #1;
    end
`endif
    reg        clk100;
    reg  [3:0] jumper;
    reg        foreign;
    wire [7:0] cand;
    wire [15:0] led;
    wire probe = (jumper < 4'd8) ? cand[jumper[2:0]] : (jumper == 4'd9) ? foreign : 1'b0;

    mt_pinfind #(.CLK_HZ(16 * 9600), .BAUD(9600)) dut (
        .clk100(clk100), .probe(probe), .cand(cand), .led(led)
    );
endmodule
