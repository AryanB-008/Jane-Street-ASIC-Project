// mt_pinfind: "pin finder" for the Boolean board's Pmod B, whose pinout the schematic and the
// reference manual give differently (pins 3/4/7/8: B16/A16 or B17/A17). Not part of Metronome.
//
// Every candidate FPGA pin of Pmod B sends its own ball name, over and over, as 9600-baud UART
// text (8N1, LSB first): "B15\r\n", "A15\r\n", ... All eight send in step, one 50-bit frame
// (5 characters) after another. Two ways to read it on the real board:
//  - logic analyzer with a UART decoder (9600 8N1) on any Pmod B pin: it prints that pin's ball;
//  - no instrument: a jumper wire from a Pmod B pin to Pmod A pin 1 (`probe`, ball B13, already
//    verified). The design compares what it reads on `probe` with each candidate's text, bit by
//    bit at mid-bit, over each whole frame; the LED of the candidate that matched a full frame
//    lights (LD0..LD7, see CAND below). LD13: something is toggling on `probe` but matches no
//    candidate. LD15: heartbeat (~1.5 Hz).
`default_nettype none
module mt_pinfind #(
    parameter CLK_HZ = 100_000_000,
    parameter BAUD   = 9600
) (
    input  wire        clk100,
    input  wire        probe,          // Pmod A pin 1 (B13), jumper from the Pmod B pin to test
    output wire [7:0]  cand,           // the eight Pmod B candidate balls, order as CAND below
    output wire [15:0] led
);
    // candidate k sends this 3-character ball name: k = 0..7
    //   0 B15   1 A15   2 B16   3 A16   4 B17   5 A17   6 C17   7 B18
    localparam [8*24-1:0] CAND = {"B18", "C17", "A17", "B17", "A16", "B16", "A15", "B15"};
    localparam integer DIV = CLK_HZ / BAUD;
    localparam integer FRAME = 50;            // 5 characters x 10 bits

    // 10-bit UART character: stop(1), data[7:0] LSB first, start(0) -> bit 0 sent first
    function [9:0] uchar(input [7:0] c);
        uchar = {1'b1, c, 1'b0};
    endfunction
    function [FRAME-1:0] frame(input integer k);
        reg [23:0] nm;
        begin
            nm = CAND[24*k +: 24];
            frame = {uchar(8'h0A), uchar(8'h0D), uchar(nm[7:0]), uchar(nm[15:8]), uchar(nm[23:16])};
        end
    endfunction

    reg [$clog2(DIV)-1:0] tick = 0;
    reg [5:0] bitpos = 0;
    always @(posedge clk100) begin
        if (tick == DIV - 1) begin
            tick <= 0;
            bitpos <= (bitpos == FRAME - 1) ? 6'd0 : bitpos + 1'b1;
        end else
            tick <= tick + 1'b1;
    end

    // outputs straight from flops
    reg [7:0] out_q = 8'hFF;
    genvar g;
    generate
        for (g = 0; g < 8; g = g + 1) begin : g_out
            localparam [FRAME-1:0] F = frame(g);
            always @(posedge clk100) out_q[g] <= F[bitpos];
        end
    endgenerate
    assign cand = out_q;

    // probe: two-flop synchronizer, sampled at mid-bit (well after out_q and the sync settle)
    reg [1:0] ps = 2'b00;
    always @(posedge clk100) ps <= {ps[0], probe};
    wire mid = (tick == DIV / 2);
    reg [7:0] miss = 8'h00;              // candidate differed somewhere in this frame
    reg       seen0 = 1'b0, seen1 = 1'b0;
    reg [7:0] match = 8'h00;
    reg       other = 1'b0;
    integer k;
    always @(posedge clk100) begin
        if (mid) begin
            for (k = 0; k < 8; k = k + 1)
                if (ps[1] != out_q[k]) miss[k] = 1'b1;
            if (ps[1]) seen1 = 1'b1; else seen0 = 1'b1;
            if (bitpos == FRAME - 1) begin
                match <= ~miss;
                other <= seen0 & seen1 & (miss == 8'hFF);
                miss  = 8'h00;
                seen0 = 1'b0;
                seen1 = 1'b0;
            end
        end
    end

    reg [25:0] beat = 0;
    always @(posedge clk100) beat <= beat + 1'b1;

    assign led = {beat[25], 1'b0, other, 5'b0, match};
endmodule
