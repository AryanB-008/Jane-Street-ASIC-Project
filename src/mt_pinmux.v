// mt_pinmux: drives the 15 output-capable pads (GPIO bits 0..14 = uo_out[0..6], uio[0..7])
// from the GPIO registers or from the timed ports (model/metronome/ports.py Ports.pads).
// A port claims its out pin and, with clock-out enabled, its clock pin while enabled; the
// lowest-numbered port wins a pin claimed twice. Open-drain (CFG[20]) applies to uio pins
// only: a 0 drives low (output enable on), a 1 releases the pin (output enable off); the pad
// value is 0 either way, so an open-drain pin can never drive 1.
`default_nettype none
module mt_pinmux (
    /* verilator lint_off UNUSEDSIGNAL */   // bits 19:15 are input-only pins
    input  wire [19:0]  gpio_out,
    /* verilator lint_on UNUSEDSIGNAL */
    input  wire [7:0]   gpio_oe,
    input  wire [3:0]   data_out,
    input  wire [3:0]   clk_out,
    input  wire [127:0] cfg,
    output reg  [14:0]  pad_val,
    output reg  [7:0]   pad_oe
);
    integer p, i;
    reg [14:0] claimed;
    /* verilator lint_off UNUSEDSIGNAL */   // only the pin/enable/open-drain fields matter here
    reg [31:0] c;
    /* verilator lint_on UNUSEDSIGNAL */
    reg [4:0]  pin;
    reg [3:0]  pi;       // pin as an index into the 15 pads
    reg [2:0]  ui;       // pin - 7 as an index into the 8 uio enables
    reg        level;
    always @(*) begin
        pad_val = gpio_out[14:0];
        pad_oe  = gpio_oe;
        claimed = 15'd0;
        for (p = 0; p < 4; p = p + 1) begin
            c = cfg[32*p +: 32];
            for (i = 0; i < 2; i = i + 1) begin
                pin   = (i == 0) ? c[4:0] : (c[17] ? c[14:10] : 5'd31);
                level = (i == 0) ? data_out[p] : clk_out[p];
                pi = pin[3:0];
                ui = pi[2:0] + 3'd1;                       // (pin - 7) mod 8 for pins 7..14
                if (c[31] && pin < 5'd15 && !claimed[pi]) begin
                    claimed[pi] = 1'b1;
                    if (c[20] && pin >= 5'd7) begin
                        pad_val[pi] = 1'b0;
                        pad_oe[ui]  = ~level;
                    end else begin
                        pad_val[pi] = level;
                        if (pin >= 5'd7) pad_oe[ui] = 1'b1;
                    end
                end
            end
        end
    end
`ifdef FORMAL
    // ---------------------------------------------------------------- formal properties
    // (formal/pinmux.sby) Not synthesized. A reference written per pad instead of per port:
    // for pad q, scan the eight sources in priority order (port 0 out, port 0 clock, port 1
    // out, ...) and take the first enabled one whose pin is q. Every pad then shows exactly
    // that one source (or the GPIO registers if none), so no pad ever has two drivers.
    function [3:0] f_owner(input [127:0] cf, input [3:0] q);   // 8 = no owner
        integer s;
        reg [31:0] cc;
        reg [4:0]  pn;
        begin
            f_owner = 4'd8;
            for (s = 7; s >= 0; s = s - 1) begin               // last hit = lowest s
                cc = cf[32*(s/2) +: 32];
                pn = (s % 2 == 0) ? cc[4:0] : (cc[17] ? cc[14:10] : 5'd31);
                if (cc[31] && pn == {1'b0, q}) f_owner = s[3:0];
            end
        end
    endfunction

    genvar q;
    generate
        for (q = 0; q < 15; q = q + 1) begin : f_pad
            wire [3:0]  own = f_owner(cfg, q[3:0]);
            wire [1:0]  k   = own[2:1];
            wire [31:0] cc  = cfg[32*k +: 32];
            wire        lvl = own[0] ? clk_out[k] : data_out[k];
            wire        od  = cc[20] && q >= 7;
            always @(*) begin
                if (own == 4'd8) begin
                    // unclaimed: the GPIO registers exactly
                    assert (pad_val[q] == gpio_out[q]);
                    if (q >= 7) assert (pad_oe[(q+1)%8] == gpio_oe[(q+1)%8]);
                end else if (od) begin
                    // open-drain: value 0, enable = ~level, so never a driven 1
                    assert (pad_val[q] == 1'b0);
                    assert (pad_oe[(q+1)%8] == ~lvl);
                end else begin
                    assert (pad_val[q] == lvl);
                    if (q >= 7) assert (pad_oe[(q+1)%8]);
                end
                // a uio pad claimed by an open-drain port never drives 1
                if (q >= 7 && own != 4'd8 && cc[20]) assert (!(pad_oe[(q+1)%8] && pad_val[q]));
                // covers: two ports on one pad (port 0 wins over port 1's out pin), clock pin
                // claimed, an unclaimed pad
                cover (own[3:1] == 3'd0 && cfg[63] && cfg[36:32] == q);
                cover (own != 4'd8 && own[0]);
                cover (own == 4'd8 && pad_val[q] != data_out[0]);
            end
            if (q >= 7) begin : f_od
                // covers: open-drain drives low / releases
                always @(*) begin
                    cover (od && pad_oe[(q+1)%8]);
                    cover (od && !pad_oe[(q+1)%8]);
                end
            end
        end
    endgenerate
`endif
endmodule
