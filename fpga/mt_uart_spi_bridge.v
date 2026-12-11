// mt_uart_spi_bridge: lets a PC drive the chip's SPI load/debug port through the board's
// USB-UART (host side: tools/mtload FpgaUartBackend).
//
// Framing (UART, 8N1, BAUD): the host sends [len_hi, len_lo, len bytes]. The bridge
//   - pulls CS_n low, waits half an SCK period,
//   - shifts every byte out on MOSI (SPI mode 0, MSB first, SCK = clk / (2*HALF)), sampling
//     MISO just before each rising SCK edge,
//   - sends each byte it received on MISO back over the UART as soon as the byte is done,
//   - after the last byte waits half a period, raises CS_n and keeps it high for a full
//     SCK period before the next frame.
// So the host gets back exactly len bytes per frame. len = 0 is a no-op (no CS_n pulse,
// nothing returned). The SPI timing is the same as tools/mtload SimBackend(div = 2*HALF),
// which the chip's system tests use. HALF >= 2 (the chip needs SCK <= clk/4); the default 4
// gives clk/8 (7.5 MHz at 60 MHz), far faster than the UART, so the bridge never waits on SPI.
//
// If a frame stalls (no byte for TIMEOUT cycles while a header or data byte is due), the
// bridge ends the frame (CS_n high), drops back to waiting for a header and sets `err`. The
// host backend waits longer than that before its first frame, so a half-sent frame from an
// earlier, killed session can never swallow a new header. `err` (sticky until reset) also
// records UART framing errors and reply-FIFO overflow (which cannot happen while the host
// keeps to the protocol: replies leave at the same rate requests arrive).
`default_nettype none
module mt_uart_spi_bridge #(
    parameter CLK_HZ  = 60_000_000,
    parameter BAUD    = 1_000_000,
    parameter HALF    = 4,                  // clk cycles per SCK half period
    parameter TIMEOUT = CLK_HZ / 20         // 50 ms
) (
    input  wire clk,
    input  wire rst,                        // synchronous, active high
    input  wire uart_rx,                    // from the USB-UART (asynchronous)
    output wire uart_tx,
    output reg  spi_sck,
    output reg  spi_cs_n,
    output reg  spi_mosi,
    input  wire spi_miso,
    output wire active,                     // a frame is in progress
    output reg  err
);
    localparam DIV = (CLK_HZ + BAUD / 2) / BAUD;

    // ------------------------------------------------------------------ UART + FIFOs
    wire       rx_valid, rx_ferr;
    wire [7:0] rx_data;
    mt_uart_rx #(.DIV(DIV)) u_rx (
        .clk(clk), .rst(rst), .rx(uart_rx), .valid(rx_valid), .data(rx_data), .ferr(rx_ferr)
    );

    wire       rq_empty, rq_full;
    wire [7:0] rq_dout;
    reg        rq_pop;
    mt_fifo #(.W(8), .LOG2(5)) u_rq (
        .clk(clk), .rst(rst), .push(rx_valid), .din(rx_data), .pop(rq_pop), .dout(rq_dout),
        .empty(rq_empty), .full(rq_full)
    );

    reg        tq_push;
    reg  [7:0] tq_din;
    wire       tq_empty, tq_full, tx_ready;
    wire [7:0] tq_dout;
    mt_fifo #(.W(8), .LOG2(5)) u_tq (
        .clk(clk), .rst(rst), .push(tq_push), .din(tq_din), .pop(tx_ready & ~tq_empty),
        .dout(tq_dout), .empty(tq_empty), .full(tq_full)
    );
    mt_uart_tx #(.DIV(DIV)) u_tx (
        .clk(clk), .rst(rst), .start(~tq_empty), .data(tq_dout), .ready(tx_ready),
        .tx(uart_tx)
    );

    // ------------------------------------------------------------------ frame engine
    localparam S_HI = 3'd0, S_LO = 3'd1, S_CS = 3'd2, S_NEXT = 3'd3, S_BLO = 3'd4,
               S_BHI = 3'd5, S_TAIL = 3'd6, S_GAP = 3'd7;
    reg [2:0]  st;
    reg [7:0]  len_hi;
    reg [15:0] left;                        // bytes of this frame not yet finished
    reg [7:0]  sh_out, sh_in;
    reg [2:0]  bitn;
    reg [7:0]  tmr;
    reg [31:0] idle;

    assign active = st != S_HI;
    wire timeout = idle >= TIMEOUT - 1;

    always @(*) rq_pop = !rq_empty && (st == S_HI || st == S_LO || st == S_NEXT);

    always @(posedge clk) begin
        tq_push <= 1'b0;
        if (rst) begin
            st <= S_HI;
            spi_sck <= 1'b0;
            spi_cs_n <= 1'b1;
            spi_mosi <= 1'b0;
            err <= 1'b0;
            len_hi <= 8'd0;
            left <= 16'd0;
            sh_out <= 8'd0;
            sh_in <= 8'd0;
            bitn <= 3'd0;
            tmr <= 8'd0;
            idle <= 32'd0;
            tq_din <= 8'd0;
        end else begin
            if (rx_ferr || (rx_valid && rq_full) || (tq_push && tq_full))
                err <= 1'b1;
            case (st)
            S_HI: begin
                idle <= 32'd0;
                if (!rq_empty) begin
                    len_hi <= rq_dout;
                    st <= S_LO;
                end
            end
            S_LO: begin
                if (!rq_empty) begin
                    idle <= 32'd0;
                    if ({len_hi, rq_dout} != 16'd0) begin
                        left <= {len_hi, rq_dout};
                        spi_cs_n <= 1'b0;
                        tmr <= HALF - 1;
                        st <= S_CS;
                    end else begin
                        st <= S_HI;
                    end
                end else if (timeout) begin
                    err <= 1'b1;
                    st <= S_HI;
                end else begin
                    idle <= idle + 1'b1;
                end
            end
            S_CS: begin
                if (tmr != 0) tmr <= tmr - 1'b1;
                else st <= S_NEXT;
            end
            S_NEXT: begin
                if (!rq_empty) begin
                    idle <= 32'd0;
                    spi_mosi <= rq_dout[7];
                    sh_out <= {rq_dout[6:0], 1'b0};
                    bitn <= 3'd0;
                    tmr <= HALF - 1;
                    st <= S_BLO;
                end else if (timeout) begin
                    idle <= 32'd0;
                    err <= 1'b1;
                    spi_cs_n <= 1'b1;
                    tmr <= 2 * HALF - 1;
                    st <= S_GAP;
                end else begin
                    idle <= idle + 1'b1;
                end
            end
            S_BLO: begin                    // SCK low, MOSI valid
                if (tmr != 0) begin
                    tmr <= tmr - 1'b1;
                end else begin
                    sh_in <= {sh_in[6:0], spi_miso};
                    spi_sck <= 1'b1;
                    tmr <= HALF - 1;
                    st <= S_BHI;
                end
            end
            S_BHI: begin                    // SCK high
                if (tmr != 0) begin
                    tmr <= tmr - 1'b1;
                end else begin
                    spi_sck <= 1'b0;
                    if (bitn == 3'd7) begin
                        tq_push <= 1'b1;
                        tq_din <= sh_in;
                        left <= left - 1'b1;
                        if (left == 16'd1) begin
                            tmr <= HALF - 1;
                            st <= S_TAIL;
                        end else begin
                            st <= S_NEXT;
                        end
                    end else begin
                        bitn <= bitn + 1'b1;
                        spi_mosi <= sh_out[7];
                        sh_out <= {sh_out[6:0], 1'b0};
                        tmr <= HALF - 1;
                        st <= S_BLO;
                    end
                end
            end
            S_TAIL: begin
                if (tmr != 0) begin
                    tmr <= tmr - 1'b1;
                end else begin
                    spi_cs_n <= 1'b1;
                    spi_mosi <= 1'b0;
                    tmr <= 2 * HALF - 1;
                    st <= S_GAP;
                end
            end
            default: begin                  // S_GAP: CS_n high time between frames
                if (tmr != 0) tmr <= tmr - 1'b1;
                else st <= S_HI;
            end
            endcase
        end
    end
endmodule
