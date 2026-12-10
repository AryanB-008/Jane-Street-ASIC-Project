// mt_port: one timed port (Plan 2, Task 3). Cycle-exact copy of model/metronome/ports.py.
//
// Timing: MMIO accesses (core W stage) see the state at the start of the cycle. At the clock
// edge that ends cycle n (NOW = n) the register writes of cycle n are applied first, then the
// port "ticks" (watcher, shifter, transfer start, OUT_AT), giving the state of cycle n+1.
// Pin outputs (data_out, clk_out) come straight from registers.
`default_nettype none
module mt_port (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [31:0] now,
    // MMIO (word offset within the port's 256-byte window)
    input  wire        sel,          // this port is addressed
    input  wire        we,
    input  wire [5:0]  woff,         // byte offset >> 2
    input  wire [31:0] wdata,        // written bytes, unwritten bytes already 0
    output reg  [31:0] rdata,
    output wire        ready,        // 0 -> the core replays the access
    // pins
    input  wire        pin_in,       // synchronized level of the selected in pin
    output wire        data_out,
    output wire        clk_out,
    output wire [31:0] cfg_o,
    // CRC unit
    output wire        crc_bit_valid,
    output wire        crc_bit
);
    localparam [5:0] R_CFG = 6'h00, R_PERIOD = 6'h01, R_WIDTH = 6'h02, R_TX = 6'h03,
                     R_RX = 6'h04, R_STATUS = 6'h05, R_START = 6'h06, R_OUTVAL = 6'h07,
                     R_OUTAT = 6'h08, R_WAIT = 6'h09, R_EVENT = 6'h0A,
                     R_CPOLY = 6'h10, R_CVAL = 6'h11, R_CCFG = 6'h12;

    // ------------------------------------------------------------------ registers
    reg [31:0] cfg;
    reg [15:0] period;
    reg [5:0]  width;
    reg        late, timed_out, rx_ovf;
    reg        start_armed;
    reg [31:0] start_time;
    reg        out_val, out_level;
    reg        oat_pending, oat_val;
    reg [31:0] oat_time;
    reg        wait_armed, wait_fired;
    reg [1:0]  wait_cond;
    reg        wait_has_to;
    reg [15:0] wait_tcnt, wait_pcnt;
    reg [31:0] event_time;
    reg        prev_in;
    // shifter
    reg        busy;
    reg [15:0] phase;
    reg [5:0]  bitcnt;
    reg [31:0] sh_tx, sh_rx;

    assign cfg_o = cfg;
    wire       lsb_first = cfg[15];
    wire       cpol      = cfg[18];
    wire       cpha      = cfg[19];
    wire       in_none   = cfg[9:5] == 5'd31;
    wire [15:0] half     = {1'b0, period[15:1]};

    // ------------------------------------------------------------------ FIFOs (4 deep)
    reg [31:0] txq [0:3];
    reg [31:0] rxq [0:3];
    reg [1:0]  tx_rd, tx_wr, rx_rd, rx_wr;
    reg [2:0]  tx_cnt, rx_cnt;

    // ------------------------------------------------------------------ MMIO readiness
    wire acc     = sel;
    wire wr      = acc & we;
    wire rd      = acc & ~we;
    wire tx_full = tx_cnt == 3'd4;
    wire rx_empty = rx_cnt == 3'd0;
    wire ev_wait = wait_armed & ~wait_fired;
    assign ready = ~((wr & woff == R_TX & tx_full) | (rd & woff == R_RX & rx_empty) |
                     (wr & woff == R_OUTAT & oat_pending) | (rd & woff == R_EVENT & ev_wait));
    wire push_tx = wr & woff == R_TX & ~tx_full;
    wire pop_rx  = rd & woff == R_RX & ~rx_empty;

    // ------------------------------------------------------------------ CRC (registers in
    // mt_crc; this port only feeds it)
    wire [31:0] crc_value, crc_poly;
    wire [8:0]  crc_cfg;
    wire [1:0]  crc_feed = crc_cfg[8:7];

    wire [15:0] w_period = (wdata[15:0] < 16'd2) ? 16'd2 : wdata[15:0];
    wire [5:0]  w_width  = (wdata[5:0] == 6'd0) ? 6'd1 :
                           (wdata[5:0] > 6'd32) ? 6'd32 : wdata[5:0];

    always @(*) begin
        rdata = 32'd0;
        case (woff)
            R_CFG:    rdata = cfg;
            R_PERIOD: rdata = {16'd0, period};
            R_WIDTH:  rdata = {26'd0, width};
            R_RX:     rdata = rxq[rx_rd];
            R_STATUS: rdata = {22'd0, rx_ovf, timed_out, late, busy, rx_cnt, tx_cnt};
            R_OUTVAL: rdata = {31'd0, out_val};
            R_EVENT:  rdata = event_time;
            R_CPOLY:  rdata = crc_poly;
            R_CVAL:   rdata = crc_value;
            R_CCFG:   rdata = {23'd0, crc_cfg};
            default:  rdata = 32'd0;
        endcase
    end

    // ------------------------------------------------------------------ outputs
    wire [4:0] wm1   = width[4:0] - 5'd1;               // width-1 (width 32 -> 31)
    wire msb_bit = sh_tx[wm1];                            // MSB-first: word is not pre-shifted
    assign data_out = busy ? (lsb_first ? sh_tx[0] : msb_bit) : out_level;
    wire clk_active = cpha ? (phase < half) : (phase >= half);
    assign clk_out  = busy ? (cpol ^ clk_active) : cpol;

    // ------------------------------------------------------------------ tick (combinational
    // view of "this cycle" for the shifter, using registers + this cycle's writes)
    wire        n_cfg_w = wr & woff == R_CFG;
    wire        en_n    = n_cfg_w ? wdata[31] : cfg[31];   // enable after this cycle's write
    wire [31:0] now1    = now + 32'd1;

    // sample / feed / end of transfer during this cycle
    wire last_phase = phase == period - 16'd1;
    wire last_bit   = bitcnt == width - 6'd1;
    wire sample     = busy & (phase == half);
    wire feed_tx    = busy & (phase == 16'd0) & (crc_feed == 2'd1);
    wire feed_rx    = sample & (crc_feed == 2'd2);
    assign crc_bit_valid = feed_tx | feed_rx;
    assign crc_bit       = feed_tx ? data_out : pin_in;
    wire rx_done    = sample & last_bit & ~in_none;
    wire xfer_end   = busy & last_phase & last_bit;

    // FIFO states after this cycle's push/pop (what the start check sees)
    wire        tx_any_n   = (tx_cnt != 3'd0) | push_tx;
    wire [31:0] tx_head    = (tx_cnt != 3'd0) ? txq[tx_rd] : wdata;
    // START_AT this cycle
    wire        start_w     = wr & woff == R_START;
    wire        armed_n     = start_w | start_armed;
    wire [31:0] stime_n     = start_w ? wdata : start_time;
    wire [31:0] sdiff       = now1 - stime_n;
    wire        start_reach = ~sdiff[31];
    wire        can_start   = (~busy | xfer_end) & tx_any_n & en_n &
                              (~armed_n | start_reach);

    wire [31:0] load_tx = tx_head;

    // watcher (state after this cycle's WAIT write)
    wire        wait_w   = wr & woff == R_WAIT;
    wire        warm     = wait_w | (wait_armed & ~wait_fired);
    wire [1:0]  wcond    = wait_w ? wdata[1:0] : wait_cond;
    wire        whit     = (wcond == 2'd0 & ~pin_in) | (wcond == 2'd1 & pin_in) |
                           (wcond == 2'd2 & ~prev_in & pin_in) | (wcond == 2'd3 & prev_in & ~pin_in);
    wire        wto_fire = ~wait_w & wait_armed & ~wait_fired & wait_has_to &
                           wait_pcnt == 16'd1 & wait_tcnt == 16'd1;

    // OUT_AT (state after this cycle's write)
    wire        oat_w    = wr & woff == R_OUTAT & ~oat_pending;
    wire [31:0] otime_n  = oat_w ? wdata : oat_time;
    wire        oval_n   = oat_w ? out_val : oat_val;
    /* verilator lint_off UNUSEDSIGNAL */   // only the sign bits of these differences matter
    wire [31:0] odiff    = now1 - otime_n;
    wire        oat_fire = (oat_w | oat_pending) & ~odiff[31];
    wire [31:0] ldiff    = now - wdata;                  // OUT_AT late: T already reached now
    /* verilator lint_on UNUSEDSIGNAL */

    // RX word as it would be completed this cycle
    // LSB-first: shift right and insert the sample at bit width-1, so after `width` samples
    // the word sits in the low bits; MSB-first: shift left, insert at bit 0.
    wire [31:0] ins_top  = {31'd0, pin_in} << wm1;
    wire [31:0] keep_lo  = ~(32'hFFFF_FFFF << wm1);       // bits below width-1
    wire [31:0] sh_rx_n  = lsb_first ? (((sh_rx >> 1) & keep_lo) | ins_top)
                                     : {sh_rx[30:0], pin_in};
    wire [31:0] rx_word  = sh_rx_n;

    always @(posedge clk) begin
        if (!rst_n) begin
            cfg <= 32'd0; period <= 16'd2; width <= 6'd8;
            late <= 1'b0; timed_out <= 1'b0; rx_ovf <= 1'b0;
            start_armed <= 1'b0; start_time <= 32'd0;
            out_val <= 1'b0; out_level <= 1'b0;
            oat_pending <= 1'b0; oat_val <= 1'b0; oat_time <= 32'd0;
            wait_armed <= 1'b0; wait_fired <= 1'b0; wait_cond <= 2'd0; wait_has_to <= 1'b0;
            wait_tcnt <= 16'd0; wait_pcnt <= 16'd0; event_time <= 32'd0; prev_in <= 1'b0;
            busy <= 1'b0; phase <= 16'd0; bitcnt <= 6'd0; sh_tx <= 32'd0; sh_rx <= 32'd0;
            tx_rd <= 2'd0; tx_wr <= 2'd0; tx_cnt <= 3'd0;
            rx_rd <= 2'd0; rx_wr <= 2'd0; rx_cnt <= 3'd0;
        end else begin
            // ---------------- register writes of this cycle
            if (wr) case (woff)
                R_CFG:    begin cfg <= wdata & 32'h801F_FFFF; out_level <= wdata[16]; end
                R_PERIOD: period <= w_period;
                R_WIDTH:  width <= w_width;
                R_STATUS: begin
                    if (wdata[7]) late <= 1'b0;
                    if (wdata[8]) timed_out <= 1'b0;
                    if (wdata[9]) rx_ovf <= 1'b0;
                end
                R_START:  begin start_armed <= 1'b1; start_time <= wdata; end
                R_OUTVAL: out_val <= wdata[0];
                R_OUTAT:  if (!oat_pending) begin
                              oat_pending <= 1'b1; oat_time <= wdata; oat_val <= out_val;
                              if (!ldiff[31]) late <= 1'b1;
                          end
                R_WAIT:   begin
                              wait_armed <= 1'b1; wait_fired <= 1'b0; wait_cond <= wdata[1:0];
                              wait_has_to <= wdata[31:16] != 16'd0;
                              wait_tcnt <= wdata[31:16]; wait_pcnt <= period;
                              timed_out <= 1'b0;
                          end
                default: ;
            endcase
            // ---------------- FIFOs
            if (push_tx) begin txq[tx_wr] <= wdata; tx_wr <= tx_wr + 2'd1; end
            if (pop_rx) rx_rd <= rx_rd + 2'd1;

            // ---------------- watcher
            if (warm) begin
                if (whit) begin
                    wait_fired <= 1'b1; event_time <= now;
                end else if (wto_fire) begin
                    wait_fired <= 1'b1; event_time <= now; timed_out <= 1'b1;
                end else if (!wait_w && wait_has_to) begin
                    if (wait_pcnt == 16'd1) begin
                        wait_pcnt <= period; wait_tcnt <= wait_tcnt - 16'd1;
                    end else wait_pcnt <= wait_pcnt - 16'd1;
                end
            end
            prev_in <= pin_in;

            // ---------------- shifter
            if (busy) begin
                if (sample) sh_rx <= sh_rx_n;
                if (last_phase) begin
                    phase  <= 16'd0;
                    bitcnt <= bitcnt + 6'd1;
                    sh_tx  <= lsb_first ? {1'b0, sh_tx[31:1]} : {sh_tx[30:0], 1'b0};
                end else phase <= phase + 16'd1;
                if (xfer_end) busy <= 1'b0;
            end
            if (can_start) begin
                busy <= 1'b1; phase <= 16'd0; bitcnt <= 6'd0; sh_rx <= 32'd0;
                sh_tx <= load_tx;
                if (armed_n && sdiff != 32'd0) late <= 1'b1;
                start_armed <= 1'b0;
            end

            // RX FIFO push (and TX FIFO pop at start), counts
            if (rx_done) begin
                if (rx_cnt - {2'd0, pop_rx} != 3'd4) begin
                    rxq[rx_wr] <= rx_word; rx_wr <= rx_wr + 2'd1;
                end else rx_ovf <= 1'b1;
            end
            // a start always consumes the FIFO head; when the FIFO was empty and a word is
            // pushed in the same cycle, that word lands in the head slot (rd == wr when empty)
            if (can_start) tx_rd <= tx_rd + 2'd1;
            tx_cnt <= tx_cnt + {2'd0, push_tx} - {2'd0, can_start};
            rx_cnt <= rx_cnt - {2'd0, pop_rx} +
                      {2'd0, rx_done & (rx_cnt - {2'd0, pop_rx} != 3'd4)};

            // ---------------- OUT_AT
            if (oat_fire) begin out_level <= oval_n; oat_pending <= 1'b0; end
        end
    end

    mt_crc u_crc (
        .clk(clk), .rst_n(rst_n),
        .cfg_we(wr & woff == R_CCFG), .cfg_wdata(wdata[8:0]), .cfg(crc_cfg),
        .poly_we(wr & woff == R_CPOLY), .poly_wdata(wdata), .poly(crc_poly),
        .val_we(wr & woff == R_CVAL), .val_wdata(wdata), .value(crc_value),
        .bit_valid(crc_bit_valid), .bit_in(crc_bit)
    );
endmodule
