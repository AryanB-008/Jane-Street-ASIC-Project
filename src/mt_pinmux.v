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
endmodule
