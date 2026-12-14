// Latch register file (mt_regfile USE_LATCH=1 cell version) vs the flop version, cycle by cycle.
// Compiled with -DSYNTHESIS so the latch instance elaborates its hand-instantiated cells; the
// cells are modelled below with small delays (clock gate 0.12 ns, latch 0.15 ns), as in silicon,
// so the gated clock opens the latches after the clock edge that updates wdata_q. Without
// delays a zero-delay simulator would race the latch against the read registers.
// Random writes (all harts, x0 included) and random reads on both ports every cycle, plus
// back-to-back write/read of the same register; every r_data1/r_data2 must match.
// Run: test/run_regfile_latch.sh (suite "regfile_latch" in scripts/run-tests.sh).
`timescale 1ns / 10ps
`default_nettype none

`ifndef PDK_MODELS
module sg13cmos5l_lgcp_1 (output wire GCLK, input wire CLK, input wire GATE);
    reg en;
    always @(CLK or GATE) if (!CLK) en = GATE;     // latch: transparent while CLK is low
    assign #0.12 GCLK = CLK & en;
endmodule

module sg13cmos5l_dlhq_1 (output wire Q, input wire D, input wire GATE);
    reg q;
    always @(GATE or D) if (GATE) q = D;           // transparent while GATE is high
    assign #0.15 Q = q;
endmodule
`endif

module tb_regfile_latch;
    reg clk = 0;
    always #5 clk = ~clk;
    reg  [1:0]  r_hart, w_hart;
    reg  [3:0]  r_idx1, r_idx2, w_idx;
    reg         w_en;
    reg  [31:0] w_data;
    wire [31:0] a1, a2, b1, b2;

    mt_regfile #(.USE_LATCH(0)) u_ref (.clk(clk), .r_hart(r_hart), .r_idx1(r_idx1),
        .r_idx2(r_idx2), .r_data1(a1), .r_data2(a2), .w_en(w_en), .w_hart(w_hart),
        .w_idx(w_idx), .w_data(w_data));
    mt_regfile #(.USE_LATCH(1)) u_dut (.clk(clk), .r_hart(r_hart), .r_idx1(r_idx1),
        .r_idx2(r_idx2), .r_data1(b1), .r_data2(b2), .w_en(w_en), .w_hart(w_hart),
        .w_idx(w_idx), .w_data(w_data));

    integer cyc, errors = 0, checked = 0, seed = 1, ncyc = 20000;
    initial begin
        if ($value$plusargs("seed=%d", seed)) ;
        if ($value$plusargs("cycles=%d", ncyc)) ;
        w_en = 0; w_hart = 0; w_idx = 0; w_data = 0; r_hart = 0; r_idx1 = 0; r_idx2 = 0;
        // fill every register of both versions with the same values first (the flop version
        // powers up as X, the latches as X too: compare only after initialisation)
        for (cyc = 0; cyc < 64; cyc = cyc + 1) begin
            @(posedge clk); #1;
            w_en = 1; {w_hart, w_idx} = cyc; w_data = $random(seed);
        end
        @(posedge clk); #1; w_en = 0;
        @(posedge clk); #1;
        for (cyc = 0; cyc < ncyc; cyc = cyc + 1) begin
            @(posedge clk); #1;
            if (^{a1, a2, b1, b2} === 1'bx || a1 !== b1 || a2 !== b2) begin
                errors = errors + 1;
                if (errors < 10)
                    $display("MISMATCH cycle %0d: ref %h %h latch %h %h", cyc, a1, a2, b1, b2);
            end
            checked = checked + 1;
            w_en = $random(seed);
            w_hart = $random(seed); w_idx = $random(seed); w_data = $random(seed);
            // a third of the time read the register written in the previous cycle
            if (($random(seed) & 3) == 0) begin
                r_hart = w_hart; r_idx1 = w_idx; r_idx2 = $random(seed);
            end else begin
                r_hart = $random(seed); r_idx1 = $random(seed); r_idx2 = $random(seed);
            end
        end
        if (errors == 0 && u_dut.g_latch.g_word[17].g_reg.g_bit[3].u_l.GATE !== 1'bx)
            $display("PASS: %0d cycles, latch register file == flop register file", checked);
        else
            $display("FAIL: %0d mismatches in %0d cycles", errors, checked);
        $finish;
    end
endmodule
