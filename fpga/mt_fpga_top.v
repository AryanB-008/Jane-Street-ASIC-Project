// mt_fpga_top: Metronome on the Real Digital Boolean Board (Spartan-7 XC7S50-1CSGA324).
//
// The chip is the unchanged Tiny Tapeout top (src/project.v -> src/mt_top.v), with
// fpga/mt_sram.v (block RAM) in place of the IHP SRAM macros and the flop register file
// (mt_regfile USE_SRAM=0, the default).
//
// Board connections (pin numbers: fpga/boolean.xdc; full table: fpga/README.md):
//   clk100        100 MHz oscillator -> MMCM -> chip clock (CLK_MHZ = 60 or 50)
//   btn_rst       BTN0: chip reset while pressed (also resets the UART bridge)
//   uart_rxd/txd  USB-UART -> UART->SPI bridge -> chip SPI port (ui_in[2:0], uo_out[7])
//   uo_pin[6:0]   uo_out[0..6]   (GPIO 0..6, outputs)
//   ui3_pin       ui_in[3]       (GPIO 15, input)
//   uio_pin[7:0]  uio[0..7]      (GPIO 7..14, bidirectional)
//   Which Pmod pin each one is on: the pin-map file (fpga/pins_*.xdc, chosen in build.tcl).
//   Default (pins_ac.xdc): Pmod A = uo_out[0..3] + uio[0..3] (everything all_four.c, UART,
//   I2C, PS/2 and SPI-flash demos use), Pmod C = uo_out[4..6], ui_in[3], uio[4..7].
//   sw[3:0]         slide switches SW0..SW3 = ui_in[4..7]      (GPIO 16..19, inputs)
//   led[15:0]       status, see below
//
// LEDs:  0 MMCM locked          1 chip held in reset      2 UART frame in progress
//        3 bridge error (sticky until reset: stalled frame, UART framing error, overflow)
//        4 heartbeat (~1 Hz: the clock runs)
//        5..11  uo_out[0..6]: on while the pin is high or has toggled in the last ~70 ms,
//               so a fast square wave (blink.c: 50 kHz) shows as steadily on
//        12..15 uio[0..3] pad level, same stretching
`default_nettype none
module mt_fpga_top #(
    parameter CLK_MHZ = 60,
    parameter BAUD    = 1_000_000,
    parameter STRETCH = 22                  // LED pulse stretch: 2**STRETCH cycles
) (
    input  wire        clk100,
    input  wire        btn_rst,
    input  wire [3:0]  sw,
    output wire [15:0] led,
    input  wire        uart_rxd,            // into the FPGA (from the USB-UART's TXD)
    output wire        uart_txd,            // out of the FPGA (to the USB-UART's RXD)
    output wire [6:0]  uo_pin,
    input  wire        ui3_pin,
    inout  wire [7:0]  uio_pin
);
    // ------------------------------------------------------------------ clock and reset
    wire clk, locked;
    mt_clkgen #(.CLK_MHZ(CLK_MHZ)) u_clk (.clk100(clk100), .clk(clk), .locked(locked));

    // Reset: asserted asynchronously while the MMCM is unlocked, held while BTN0 is pressed,
    // released synchronously 16 cycles after both are fine.
    reg [1:0] btn_s = 2'b11;
    always @(posedge clk) btn_s <= {btn_s[0], btn_rst};
    reg [4:0] rst_cnt = 5'd0;
    always @(posedge clk or negedge locked) begin
        if (!locked)
            rst_cnt <= 5'd0;
        else if (btn_s[1])
            rst_cnt <= 5'd0;
        else if (!rst_cnt[4])
            rst_cnt <= rst_cnt + 1'b1;
    end
    wire rst_n = rst_cnt[4];

    // ------------------------------------------------------------------ the chip
    wire [7:0] ui_in, uo_out, uio_in, uio_out, uio_oe;
    wire       spi_sck, spi_cs_n, spi_mosi;

    // keep_hierarchy: the chip stays one netlist module with the Tiny Tapeout ports, so
    // fpga/sim/netlist-test.sh can run the chip's own test suites on exactly the logic that
    // goes into the bitstream (Vivado writes it as fpga/out/build_<MHz>/chip_funcsim.v).
    (* keep_hierarchy = "yes" *)
    tt_um_metronome_protocol_emu u_chip (
        .ui_in(ui_in), .uo_out(uo_out), .uio_in(uio_in), .uio_out(uio_out), .uio_oe(uio_oe),
        .ena(1'b1), .clk(clk), .rst_n(rst_n)
    );

    assign ui_in = {sw[3:0], ui3_pin, spi_mosi, spi_cs_n, spi_sck};
    assign uo_pin = uo_out[6:0];

    genvar g;
    generate
        for (g = 0; g < 8; g = g + 1) begin : g_uio
            IOBUF u_iob (.I(uio_out[g]), .T(~uio_oe[g]), .O(uio_in[g]), .IO(uio_pin[g]));
        end
    endgenerate

    // ------------------------------------------------------------------ UART -> SPI bridge
    wire br_active, br_err;
    mt_uart_spi_bridge #(.CLK_HZ(CLK_MHZ * 1_000_000), .BAUD(BAUD)) u_bridge (
        .clk(clk), .rst(~rst_n), .uart_rx(uart_rxd), .uart_tx(uart_txd),
        .spi_sck(spi_sck), .spi_cs_n(spi_cs_n), .spi_mosi(spi_mosi), .spi_miso(uo_out[7]),
        .active(br_active), .err(br_err)
    );

    // ------------------------------------------------------------------ LEDs
    reg [25:0] beat = 26'd0;
    always @(posedge clk) beat <= beat + 1'b1;

    // pulse stretchers: {uio[3:0], uo_out[6:0], bridge active}
    wire [11:0] mon = {uio_in[3:0], uo_out[6:0], br_active};
    reg  [11:0] mon_q = 12'd0;
    reg  [11:0] lit = 12'd0;
    reg  [STRETCH-1:0] cnt [0:11];
    integer k;
    initial for (k = 0; k < 12; k = k + 1) cnt[k] = {STRETCH{1'b0}};
    always @(posedge clk) begin
        mon_q <= mon;
        for (k = 0; k < 12; k = k + 1) begin
            if (mon[k] != mon_q[k] || (k == 0 && mon[0]))
                cnt[k] <= {STRETCH{1'b1}};
            else if (cnt[k] != 0)
                cnt[k] <= cnt[k] - 1'b1;
            lit[k] <= mon_q[k] || cnt[k] != 0;
        end
    end

    assign led = {lit[11:1], beat[25], br_err, lit[0], ~rst_n, locked};
endmodule
