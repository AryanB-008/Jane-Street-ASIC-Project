// UART receiver and transmitter for the FPGA wrapper (8 data bits, no parity, 1 stop bit,
// LSB first). DIV = clock cycles per bit (CLK_HZ / BAUD, e.g. 60 at 60 MHz and 1 Mbaud).
`default_nettype none

// Receiver: `rx` is asynchronous (synchronized here). A byte is reported with a one-cycle
// `valid` pulse after the middle of its stop bit; a byte whose stop bit is low is dropped and
// reported with a one-cycle `ferr` pulse instead.
module mt_uart_rx #(
    parameter DIV = 60
) (
    input  wire       clk,
    input  wire       rst,
    input  wire       rx,
    output reg        valid,
    output reg  [7:0] data,
    output reg        ferr
);
    localparam CW = $clog2(DIV + 1);
    reg        s1, s2;                     // synchronizer (idle high)
    reg        busy;
    reg [3:0]  bitn;                       // 0 = start bit, 1..8 = data, 9 = stop
    reg [CW-1:0] cnt;
    reg [7:0]  sh;

    always @(posedge clk) begin
        valid <= 1'b0;
        ferr  <= 1'b0;
        if (rst) begin
            s1 <= 1'b1;
            s2 <= 1'b1;
            busy <= 1'b0;
            bitn <= 4'd0;
            cnt <= {CW{1'b0}};
            sh <= 8'd0;
            data <= 8'd0;
        end else begin
            s1 <= rx;
            s2 <= s1;
            if (!busy) begin
                if (!s2) begin                 // start bit edge: sample half a bit later
                    busy <= 1'b1;
                    bitn <= 4'd0;
                    cnt  <= DIV / 2 - 1;
                end
            end else if (cnt != 0) begin
                cnt <= cnt - 1'b1;
            end else begin                     // middle of bit `bitn`
                cnt <= DIV - 1;
                if (bitn == 4'd0) begin
                    if (s2) busy <= 1'b0;      // glitch, not a start bit
                    bitn <= 4'd1;
                end else if (bitn != 4'd9) begin
                    sh   <= {s2, sh[7:1]};
                    bitn <= bitn + 1'b1;
                end else begin
                    busy <= 1'b0;
                    if (s2) begin
                        valid <= 1'b1;
                        data  <= sh;
                    end else begin
                        ferr <= 1'b1;
                    end
                end
            end
        end
    end
endmodule

// Transmitter: takes a byte when `start` is high and `ready` is high.
module mt_uart_tx #(
    parameter DIV = 60
) (
    input  wire       clk,
    input  wire       rst,
    input  wire       start,
    input  wire [7:0] data,
    output wire       ready,
    output reg        tx
);
    localparam CW = $clog2(DIV + 1);
    reg [9:0]  sh;                         // {stop, data, start}, shifted out LSB first
    reg [3:0]  left;                       // bits still to send
    reg [CW-1:0] cnt;

    assign ready = left == 4'd0;

    always @(posedge clk) begin
        if (rst) begin
            tx <= 1'b1;
            sh <= 10'h3FF;
            left <= 4'd0;
            cnt <= {CW{1'b0}};
        end else if (left == 4'd0) begin
            if (start) begin
                tx   <= 1'b0;              // start bit
                sh   <= {1'b1, 1'b1, data};
                left <= 4'd10;
                cnt  <= DIV - 1;
            end
        end else if (cnt != 0) begin
            cnt <= cnt - 1'b1;
        end else begin
            left <= left - 1'b1;
            cnt  <= DIV - 1;
            if (left != 4'd1) begin
                tx <= sh[0];
                sh <= {1'b1, sh[9:1]};
            end
        end
    end
endmodule
