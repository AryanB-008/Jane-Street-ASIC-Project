// mt_ports: the four timed ports, their MMIO window (core addresses 0x2000_1000..0x2000_13FF)
// and the selection of each port's in pin and external clock pin from the 20 GPIO pins.
//
// Timing: a port's in pin 0..6 is a pad output, i.e. the pin mux result of this cycle (the
// claiming port's out/clock level, or the GPIO register when no port claims the pad). Instead
// of re-running the pin mux claim chain on the CFG registers every cycle, the source of each
// port's in pin is decoded once per CFG change into one-hot selects, registered from the CFG
// value of the next cycle (mt_port.cfg_n), so the selects always describe the current CFG.
// The in pin then is a one-hot AND-OR of registered levels: same value every cycle as
// pins[in_pin] with pins[6:0] = the pin mux output (checked by the FORMAL_PORTS block below).
`default_nettype none
module mt_ports (
    input  wire         clk,
    input  wire         rst_n,
    input  wire [31:0]  now,
    // MMIO from the core (W stage); sel = the access is in the port window
    input  wire         sel,
    input  wire         we,
    /* verilator lint_off UNUSEDSIGNAL */   // decoded by mt_periph / word-aligned
    input  wire [15:0]  addr,          // byte address within the 64 KB MMIO window
    /* verilator lint_on UNUSEDSIGNAL */
    input  wire [31:0]  wdata,         // written bytes, unwritten bytes already 0
    output wire [31:0]  rdata,
    output wire         ready,
    // pins: levels the ports read (bits 0..6 = pad outputs, 7..19 synchronized inputs).
    // Bits 0..6 are not read: the selects below rebuild them from gpio_lo and the port outputs.
    /* verilator lint_off UNUSEDSIGNAL */
    input  wire [19:0]  pins,
    /* verilator lint_on UNUSEDSIGNAL */
    input  wire [6:0]   gpio_lo,       // GPIO output register bits 0..6 (unclaimed pads 0..6)
    // to the pin mux
    output wire [3:0]   data_out,
    output wire [3:0]   clk_out,
    output wire [127:0] cfg
);
    wire [1:0] k = addr[9:8];
    wire [31:0] rd [0:3];
    wire [3:0]  rdy;
    wire [127:0] cfg_n;                // every port's CFG of the next cycle

    // Source of one port's in pin for a given CFG set: {in pin 7..19 (one-hot), GPIO bit
    // 0..6 of an unclaimed pad (one-hot), claiming source s (one-hot; s = 2*port + clock)}.
    // The owner search is mt_pinmux's: enabled port, lowest source number wins the pad.
    function [27:0] in_src(input [127:0] cf, input [4:0] in_pin);
        integer s;
        /* verilator lint_off UNUSEDSIGNAL */   // only the enable and pin fields matter here
        reg [31:0] cc;
        /* verilator lint_on UNUSEDSIGNAL */
        reg [4:0]  pn;
        reg [3:0]  own;                // 8 = no owner
        begin
            in_src = 28'd0;
            own = 4'd8;
            for (s = 7; s >= 0; s = s - 1) begin               // last hit = lowest s
                cc = cf[32*(s/2) +: 32];
                pn = (s % 2 == 0) ? cc[4:0] : (cc[17] ? cc[14:10] : 5'd31);
                if (cc[31] && pn == in_pin) own = s[3:0];
            end
            if (in_pin >= 5'd7 && in_pin < 5'd20)
                in_src[15 + (in_pin - 5'd7)] = 1'b1;
            else if (in_pin < 5'd7) begin
                if (own == 4'd8) in_src[8 + in_pin] = 1'b1;
                else             in_src[{2'b00, own[2:0]}] = 1'b1;
            end
        end
    endfunction

    // source levels in source order: port p out = 2p, port p clock = 2p+1
    wire [7:0] lvl = {clk_out[3], data_out[3], clk_out[2], data_out[2],
                      clk_out[1], data_out[1], clk_out[0], data_out[0]};

`ifdef FORMAL_PORTS
    // ---------------------------------------------------------------- formal properties
    // (formal/ports.sby, FORMAL_PORTS) Not synthesized. After the first clock edge each port's
    // selects equal the decode of its current CFG, and its in pin equals the original
    // selection pins[in_pin], with pins[6:0] from mt_pinmux (as wired in mt_periph,
    // gpio_out[6:0] = gpio_lo) and 0 for in_pin >= 20.
    reg f_past;
    initial f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    wire [14:0] f_pad;
    mt_pinmux f_mux (.gpio_out({13'd0, gpio_lo}), .gpio_oe(8'd0), .data_out(data_out),
                     .clk_out(clk_out), .cfg(cfg), .pad_val(f_pad), .pad_oe());
    wire [19:0] f_pins = {pins[19:7], f_pad[6:0]};
`endif

    genvar g;
    generate
        for (g = 0; g < 4; g = g + 1) begin : g_port
            wire [31:0] c;
            reg  [27:0] src;           // in_src(cfg) of the current cycle
            always @(posedge clk) src <= in_src(cfg_n, cfg_n[32*g+5 +: 5]);
            wire        pin_in = |(src[7:0] & lvl) | |(src[14:8] & gpio_lo) |
                                 |(src[27:15] & pins[19:7]);
            // external clock pin (Plan 3 Task 3): the same registered one-hot selection
            reg  [27:0] ck_src;        // in_src(cfg) for the clock pin CFG[14:10]
            always @(posedge clk) ck_src <= in_src(cfg_n, cfg_n[32*g+10 +: 5]);
            wire        ck_in  = |(ck_src[7:0] & lvl) | |(ck_src[14:8] & gpio_lo) |
                                 |(ck_src[27:15] & pins[19:7]);
            /* verilator lint_off PINCONNECTEMPTY */
            mt_port u_port (
                .clk(clk), .rst_n(rst_n), .now(now),
                .sel(sel & k == g), .we(we), .woff(addr[7:2]), .wdata(wdata),
                .rdata(rd[g]), .ready(rdy[g]),
                .pin_in(pin_in), .ck_in(ck_in), .data_out(data_out[g]), .clk_out(clk_out[g]),
                .cfg_o(c), .cfg_n(cfg_n[32*g +: 32]), .crc_bit_valid(), .crc_bit()
            );
            /* verilator lint_on PINCONNECTEMPTY */
            assign cfg[32*g +: 32] = c;
`ifdef FORMAL_PORTS
            wire [4:0] f_ip = c[9:5];
            wire [4:0] f_cp = c[14:10];
            always @(*) if (f_past) begin
                assert (src == in_src(cfg, f_ip));
                assert (pin_in == ((f_ip < 5'd20) ? f_pins[f_ip] : 1'b0));
                assert (ck_src == in_src(cfg, f_cp));
                assert (ck_in == ((f_cp < 5'd20) ? f_pins[f_cp] : 1'b0));
            end
`endif
        end
    endgenerate

    assign rdata = rd[k];
    assign ready = rdy[k];

endmodule
