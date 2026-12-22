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
    /* verilator lint_off UNUSEDSIGNAL */   // only the pin/enable/open-drain fields matter here
    input  wire [127:0] cfg,
    /* verilator lint_on UNUSEDSIGNAL */
    output wire [14:0]  pad_val,
    output wire [7:0]   pad_oe
);
    // Eight sources in priority order: port 0 out, port 0 clock, port 1 out, ... Each pad compares
    // its number with all eight at once and takes the first hit, so the path from CFG to a pad is
    // one comparison, one priority pick and one select (a loop over the ports chained all eight).
    wire [7:0]  s_en, s_lvl, s_od;
    wire [39:0] s_pin;
    genvar p, q;
    generate
        for (p = 0; p < 4; p = p + 1) begin : g_src
            assign s_en[2*p]           = cfg[32*p + 31];
            assign s_en[2*p + 1]       = cfg[32*p + 31] & cfg[32*p + 17];
            assign s_pin[10*p +: 5]     = cfg[32*p +: 5];
            assign s_pin[10*p + 5 +: 5] = cfg[32*p + 10 +: 5];
            assign s_lvl[2*p]          = data_out[p];
            assign s_lvl[2*p + 1]      = clk_out[p];
            assign s_od[2*p +: 2]       = {2{cfg[32*p + 20]}};
        end
        for (q = 0; q < 15; q = q + 1) begin : g_pad
            wire [7:0] hit;
            for (p = 0; p < 8; p = p + 1) begin : g_hit
                assign hit[p] = s_en[p] & s_pin[5*p +: 5] == q;
            end
            wire [7:0] first = hit & (~hit + 8'd1);      // lowest-numbered hit only
            wire       lvl   = |(first & s_lvl);
            if (q >= 7) begin : g_uio
                wire od = |(first & s_od);
                assign pad_val[q]          = |hit ? lvl & ~od : gpio_out[q];
                assign pad_oe[(q + 1) % 8] = |hit ? ~(od & lvl) : gpio_oe[(q + 1) % 8];
            end else begin : g_uo
                assign pad_val[q] = |hit ? lvl : gpio_out[q];
            end
        end
    endgenerate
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
