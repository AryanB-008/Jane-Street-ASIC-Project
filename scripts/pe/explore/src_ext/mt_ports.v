// mt_ports: the four timed ports, their MMIO window (core addresses 0x2000_1000..0x2000_13FF)
// and the selection of each port's in pin from the 20 GPIO pins.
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
    // pins: levels the ports read (bits 0..6 = pad outputs, 7..19 synchronized inputs)
    input  wire [19:0]  pins,
    // to the pin mux
    output wire [3:0]   data_out,
    output wire [3:0]   clk_out,
    output wire [127:0] cfg
);
    wire [1:0] k = addr[9:8];
    wire [31:0] rd [0:3];
    wire [3:0]  rdy;

    genvar g;
    generate
        for (g = 0; g < 4; g = g + 1) begin : g_port
            wire [31:0] c;
            wire [4:0]  in_pin = c[9:5];
            wire        pin_in = (in_pin < 5'd20) ? pins[in_pin] : 1'b0;
            wire [4:0]  ck_pin = c[14:10];                 // external clock (Plan 3 Task 3)
            wire        ck_in  = (ck_pin < 5'd20) ? pins[ck_pin] : 1'b0;
            /* verilator lint_off PINCONNECTEMPTY */
            mt_port u_port (
                .clk(clk), .rst_n(rst_n), .now(now),
                .sel(sel & k == g), .we(we), .woff(addr[7:2]), .wdata(wdata),
                .rdata(rd[g]), .ready(rdy[g]),
                .pin_in(pin_in), .ck_in(ck_in), .data_out(data_out[g]), .clk_out(clk_out[g]), .cfg_o(c),
                .crc_bit_valid(), .crc_bit()
            );
            /* verilator lint_on PINCONNECTEMPTY */
            assign cfg[32*g +: 32] = c;
        end
    endgenerate

    assign rdata = rd[k];
    assign ready = rdy[k];
endmodule
