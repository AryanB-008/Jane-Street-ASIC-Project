// mt_port: one timed port (Plan 2, Task 3). Cycle-exact copy of model/metronome/ports.py.
//
// Timing: MMIO accesses (core W stage) see the state at the start of the cycle. At the clock
// edge that ends cycle n (NOW = n) the register writes of cycle n are applied first, then the
// port "ticks" (watcher, shifter, transfer start, OUT_AT), giving the state of cycle n+1.
// Pin outputs (data_out, clk_out) come straight from registers.
// Plan 3 Task 1: WAIT[2] start on event (wait_soe), STATUS[10] = WAIT armed and not fired,
// a late OUT_AT acts next cycle even at the counter-wrap edge.
// Plan 3 Task 3: CFG[21] EXTCLK (shift on edges of the clock pin ck_in instead of the PERIOD
// timer), CFG[22] FRAME (in-pin change while the clock is high: STATUS[11] START / [12] STOP,
// aborts the transfer), clock stretching (clock-out = ~stretch with EXTCLK). Five new flops
// (prev_ck, smp, stretch, two flags) + two CFG bits; the shifter, counters and FIFOs are shared.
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
    input  wire        ck_in,        // synchronized level of the clock pin (CFG[14:10])
    output wire        data_out,
    output wire        clk_out,
    output wire [31:0] cfg_o,
    output wire [31:0] cfg_n,        // CFG of the next cycle (this cycle's write, reset)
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
    reg        wait_soe;         // start on event armed (WAIT[2]); holds transfer starts
    reg [15:0] wait_tcnt, wait_pcnt;
    reg [31:0] event_time;
    reg        prev_in;
    // external clock (Plan 3 Task 3)
    reg        prev_ck;          // clock pin level last cycle
    reg        smp;              // EXTCLK: the current bit has been sampled
    reg        stretch;          // EXTCLK: hold the clock pin low
    reg        fl_start, fl_stop; // FRAME: in pin fell / rose while the clock was high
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
    wire        ext       = cfg[21];
    wire        frame     = cfg[22];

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
            R_STATUS: rdata = {19'd0, fl_stop, fl_start, ev_wait, rx_ovf, timed_out, late, busy,
                               rx_cnt, tx_cnt};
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
    assign clk_out  = ext ? ~stretch : busy ? (cpol ^ clk_active) : cpol;

    // ------------------------------------------------------------------ tick (combinational
    // view of "this cycle" for the shifter, using registers + this cycle's writes)
    wire        n_cfg_w = wr & woff == R_CFG;
    // cfg's next value exactly as the register update below computes it (mt_ports registers
    // pin selections derived from it, so they always match the current cfg)
    assign cfg_n = !rst_n ? 32'd0 : n_cfg_w ? (wdata & 32'hC07F_FFFF) : cfg;
    wire        en_n    = n_cfg_w ? wdata[31] : cfg[31];   // enable after this cycle's write
    wire [31:0] now1    = now + 32'd1;

    // external clock: edges of ck_in; S = ~(CPOL ^ CPHA) is the level a sample edge goes to
    wire ck_edge    = ext & (ck_in ^ prev_ck);
    wire s_edge     = ck_edge & (ck_in ^ cpol ^ cpha);
    wire d_edge     = ck_edge & ~(ck_in ^ cpol ^ cpha);
    wire frame_ev   = ext & frame & ck_in & prev_ck & (pin_in ^ prev_in);
    wire ph_half    = phase == half;
    // sample / feed / end of transfer during this cycle
    wire last_phase = phase == period - 16'd1;
    wire last_bit   = bitcnt == width - 6'd1;
    wire sample     = busy & (ext ? s_edge : ph_half);
    wire adv        = ext ? (d_edge & smp) : last_phase;     // next bit (or end) after this cycle
    wire x_abort    = busy & frame_ev;
    wire feed_tx    = (ext ? sample : busy & (phase == 16'd0)) & (crc_feed == 2'd1);
    wire feed_rx    = sample & (crc_feed == 2'd2);
    assign crc_bit_valid = feed_tx | feed_rx;
    assign crc_bit       = feed_tx ? data_out : pin_in;
    wire rx_done    = sample & last_bit & ~in_none;
    wire xfer_end   = busy & adv & last_bit;

    // watcher (state after this cycle's WAIT write)
    wire        wait_w   = wr & woff == R_WAIT;
    wire        warm     = wait_w | (wait_armed & ~wait_fired);
    wire [1:0]  wcond    = wait_w ? wdata[1:0] : wait_cond;
    wire        whit     = (wcond == 2'd0 & ~pin_in) | (wcond == 2'd1 & pin_in) |
                           (wcond == 2'd2 & ~prev_in & pin_in) | (wcond == 2'd3 & prev_in & ~pin_in);
    wire        wto_fire = ~wait_w & wait_armed & ~wait_fired & wait_has_to &
                           wait_pcnt == 16'd1 & wait_tcnt == 16'd1;

    // FIFO states after this cycle's push/pop (what the start check sees)
    wire        tx_any_n   = (tx_cnt != 3'd0) | push_tx;
    wire [31:0] tx_head    = (tx_cnt != 3'd0) ? txq[tx_rd] : wdata;
    // START_AT this cycle
    wire        start_w     = wr & woff == R_START;
    wire        armed_n     = start_w | start_armed;
    wire [31:0] stime_n     = start_w ? wdata : start_time;
    wire [31:0] sdiff       = now1 - stime_n;
    wire        start_reach = ~sdiff[31];
    // start on event (WAIT[2]): while armed, no transfer starts; the hit arms START_AT for
    // NOW + PERIOD (it never starts in the same cycle: PERIOD >= 2)
    wire        soe_n       = wait_w ? wdata[2] : (~start_w & wait_soe);
    wire        ev_start    = warm & whit & soe_n;
    wire        can_start   = (~busy | xfer_end | x_abort) & tx_any_n & en_n & ~soe_n &
                              (~armed_n | start_reach);

    wire [31:0] load_tx = tx_head;
    wire        busy_n  = (busy & ~xfer_end & ~x_abort) | can_start;   // a transfer runs next cycle

    // OUT_AT (state after this cycle's write)
    wire        oat_w    = wr & woff == R_OUTAT & ~oat_pending;
    wire [31:0] otime_n  = oat_w ? wdata : oat_time;
    wire        oval_n   = oat_w ? out_val : oat_val;
    /* verilator lint_off UNUSEDSIGNAL */   // only the sign bits of these differences matter
    wire [31:0] odiff    = now1 - otime_n;
    wire [31:0] ldiff    = now - wdata;                  // OUT_AT late: T already reached now
    /* verilator lint_on UNUSEDSIGNAL */
    // a late OUT_AT acts next cycle whatever the distance to T (also T = NOW - (2^31 - 1),
    // where NOW + 1 would read as 2^31 ahead)
    wire        oat_fire = (oat_w & ~ldiff[31]) | ((oat_w | oat_pending) & ~odiff[31]);

    // RX word as it would be completed this cycle
    // LSB-first: shift right and insert the sample at bit width-1, so after `width` samples
    // the word sits in the low bits; MSB-first: shift left, insert at bit 0.
    wire [31:0] ins_top  = {31'd0, pin_in} << wm1;
    wire [31:0] keep_lo  = ~(32'hFFFF_FFFF << wm1);       // bits below width-1
    wire [31:0] sh_rx_n  = lsb_first ? (((sh_rx >> 1) & keep_lo) | ins_top)
                                     : {sh_rx[30:0], pin_in};
    wire [31:0] rx_word  = sh_rx_n;

    // ------------------------------------------------------------------ edge capture
    // (Plan 3 Task 2) CFG[30] SNIFF, as written this cycle: every change of the in pin against
    // last cycle's level (prev_in, shared with WAIT) pushes {new level, NOW[30:0]} into the RX
    // FIFO instead of the shifter's words; full FIFO -> word dropped, RX_OVERFLOW set. No new
    // registers: a 2:1 mux in front of the RX FIFO write port.
    wire        sniff_n  = n_cfg_w ? wdata[30] : cfg[30];
    wire        rx_push  = sniff_n ? (pin_in ^ prev_in) : rx_done;
    wire [31:0] rx_wdata = sniff_n ? {pin_in, now[30:0]} : rx_word;

    always @(posedge clk) begin
        if (!rst_n) begin
            cfg <= 32'd0; period <= 16'd2; width <= 6'd8;
            late <= 1'b0; timed_out <= 1'b0; rx_ovf <= 1'b0;
            start_armed <= 1'b0; start_time <= 32'd0;
            out_val <= 1'b0; out_level <= 1'b0;
            oat_pending <= 1'b0; oat_val <= 1'b0; oat_time <= 32'd0;
            wait_armed <= 1'b0; wait_fired <= 1'b0; wait_cond <= 2'd0; wait_has_to <= 1'b0;
            wait_soe <= 1'b0;
            wait_tcnt <= 16'd0; wait_pcnt <= 16'd0; event_time <= 32'd0; prev_in <= 1'b0;
            busy <= 1'b0; phase <= 16'd0; bitcnt <= 6'd0; sh_tx <= 32'd0; sh_rx <= 32'd0;
            prev_ck <= 1'b0; smp <= 1'b0; stretch <= 1'b0; fl_start <= 1'b0; fl_stop <= 1'b0;
            tx_rd <= 2'd0; tx_wr <= 2'd0; tx_cnt <= 3'd0;
            rx_rd <= 2'd0; rx_wr <= 2'd0; rx_cnt <= 3'd0;
        end else begin
            // ---------------- register writes of this cycle
            if (wr) case (woff)
                R_CFG:    begin cfg <= wdata & 32'hC07F_FFFF; out_level <= wdata[16]; end
                R_PERIOD: period <= w_period;
                R_WIDTH:  width <= w_width;
                R_STATUS: begin
                    if (wdata[7]) late <= 1'b0;
                    if (wdata[8]) timed_out <= 1'b0;
                    if (wdata[9]) rx_ovf <= 1'b0;
                    if (wdata[11]) fl_start <= 1'b0;
                    if (wdata[12]) fl_stop <= 1'b0;
                end
                R_START:  begin start_armed <= 1'b1; start_time <= wdata; wait_soe <= 1'b0; end
                R_OUTVAL: out_val <= wdata[0];
                R_OUTAT:  if (!oat_pending) begin
                              oat_pending <= 1'b1; oat_time <= wdata; oat_val <= out_val;
                              if (!ldiff[31]) late <= 1'b1;
                          end
                R_WAIT:   begin
                              wait_armed <= 1'b1; wait_fired <= 1'b0; wait_cond <= wdata[1:0];
                              wait_soe <= wdata[2];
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
            prev_ck <= ck_in;
            if (frame_ev) begin
                if (pin_in) fl_stop <= 1'b1; else fl_start <= 1'b1;
            end
            // start on event: as if START_AT(NOW + PERIOD) were written in this cycle
            if (ev_start) begin
                wait_soe <= 1'b0; start_armed <= 1'b1; start_time <= now + {16'd0, period};
            end

            // ---------------- shifter
            if (busy) begin
                if (sample) begin sh_rx <= sh_rx_n; smp <= 1'b1; end
                if (adv) begin
                    smp    <= 1'b0;
                    bitcnt <= bitcnt + 6'd1;
                    sh_tx  <= lsb_first ? {1'b0, sh_tx[31:1]} : {sh_tx[30:0], 1'b0};
                end
                // phase within the bit (timed); with EXTCLK the same counter only times the
                // stretch release (first cycle with phase == PERIOD/2)
                if (last_phase) phase <= 16'd0;
                else phase <= phase + 16'd1;
                if (xfer_end | x_abort) busy <= 1'b0;
            end
            // clock stretching: held from a drive edge that leaves the port without a transfer,
            // released when a transfer has run PERIOD/2 cycles
            if (busy_n) stretch <= ext & stretch & ~(busy & ph_half);
            else        stretch <= ext & (stretch | d_edge);
            if (can_start) begin
                busy <= 1'b1; phase <= 16'd0; bitcnt <= 6'd0; sh_rx <= 32'd0; smp <= 1'b0;
                sh_tx <= load_tx;
                if (armed_n && sdiff != 32'd0) late <= 1'b1;
                start_armed <= 1'b0;
            end

            // RX FIFO push (and TX FIFO pop at start), counts
            if (rx_push) begin
                if (rx_cnt - {2'd0, pop_rx} != 3'd4) begin
                    rxq[rx_wr] <= rx_wdata; rx_wr <= rx_wr + 2'd1;
                end else rx_ovf <= 1'b1;
            end
            // a start always consumes the FIFO head; when the FIFO was empty and a word is
            // pushed in the same cycle, that word lands in the head slot (rd == wr when empty)
            if (can_start) tx_rd <= tx_rd + 2'd1;
            tx_cnt <= tx_cnt + {2'd0, push_tx} - {2'd0, can_start};
            rx_cnt <= rx_cnt - {2'd0, pop_rx} +
                      {2'd0, rx_push & (rx_cnt - {2'd0, pop_rx} != 3'd4)};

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
`ifdef FORMAL
    // ================================================================ formal properties
    // (formal/port.sby) Not synthesized. NOW is a free-running input (now' = now + 1). The
    // f_* registers are a second, spec-level model of the port written from the rules in
    // model/metronome/ports.py (absolute times, a cycle counter per transfer, a shadow word
    // per FIFO); the asserts tie the RTL to it.
    //
    // Software contract (assumed; model/metronome/ports.py and this file's header):
    //   - PERIOD and WIDTH are not written while a transfer is running (busy);
    //   - PERIOD is not written while a WAIT with a timeout or with start on event is armed and
    //     has not fired (the RTL reloads its period counter from PERIOD and adds PERIOD at the
    //     event; the ISS fixes the deadline at commit; documented as undefined in the plan's
    //     pinned rules).
    //   - EXTCLK (CFG[21]) is not changed while a transfer is running (Plan 3 Task 3).
    // A CFG write during a transfer is allowed otherwise; the bit-content checks skip that
    // transfer.
    reg f_past;
    initial f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    initial assume (!rst_n);
    always @(posedge clk) if (f_past && $past(rst_n)) assume (now == $past(now) + 32'd1);
    // cfg_n is exactly the next cycle's CFG (mt_ports registers its pin selects from it)
    always @(posedge clk) if (f_past) assert (cfg == $past(cfg_n));
    always @(*) begin
        if (busy) assume (!(wr && (woff == R_PERIOD || woff == R_WIDTH)));
        if (wait_armed && !wait_fired && (wait_has_to || wait_soe))
            assume (!(wr && woff == R_PERIOD));
        if (busy) assume (!(wr && woff == R_CFG && wdata[21] != cfg[21]));
        // (The OUT_AT corner T = NOW - (2^31 - 1) is no longer excluded: Plan 3 Task 1 made
        // every late OUT_AT act next cycle.)
    end

    // (int32)(n - t) >= 0
    function f_reached(input [31:0] n, input [31:0] t);
        reg [31:0] d;
        begin
            d = n - t;
            f_reached = ~d[31];
        end
    endfunction

    // accesses that commit this cycle (the core replays the others)
    wire f_w      = sel & we & ready;
    wire f_r      = sel & ~we & ready;
    wire f_wcfg   = f_w & woff == R_CFG;
    wire f_wstat  = f_w & woff == R_STATUS;
    wire f_wstart = f_w & woff == R_START;
    wire f_woat   = f_w & woff == R_OUTAT;
    wire f_wwait  = f_w & woff == R_WAIT;
    wire f_push   = f_w & woff == R_TX;
    wire f_pop    = f_r & woff == R_RX;

    // ---------------------------------------------------------------- spec-level state
    reg        f_lvl;                 // rest level of the out pin
    reg        f_opend, f_oV;         // OUT_AT outstanding: level f_oV shows from NOW == f_oT
    reg [31:0] f_oT;
    reg        f_late;
    reg        f_sarm;                // START_AT armed for f_sT
    reg [31:0] f_sT;
    reg [21:0] f_el;                  // cycles since the running transfer started
    reg [15:0] f_ph;                  // phase within the bit
    reg [5:0]  f_bi;                  // bit index
    reg        f_xclean;              // no CFG write since the running transfer started
    reg [31:0] f_racc;                // RX bits sampled so far, at their final positions
    reg        f_wa, f_wd, f_whas, f_tout;
    reg [1:0]  f_wc;
    reg [31:0] f_wn, f_ev;            // NOW of the WAIT commit; event time
    reg [15:0] f_wcyc, f_wper;        // cycles since the commit - 1 = f_wper * P + f_wcyc
    reg        f_prev;
    reg [15:0] f_wto;                 // timeout of the last WAIT, in periods
    reg        f_soe;                 // start on event armed: no transfer may start
    reg        f_sev;                 // START_AT was armed by an event (not by a write)
    // external clock (Plan 3 Task 3), spec side
    reg        f_pck;                 // clock pin level last cycle
    reg        f_smp;                 // the current bit has been sampled
    reg        f_fs, f_fp;            // START / STOP flags

    wire [15:0] f_half  = period >> 1;
    // external clock: an edge of the clock pin; a sample edge goes to S = ~(CPOL ^ CPHA), a
    // drive edge away from it; framing = in-pin change with the clock high now and before
    wire        f_ext   = cfg[21];
    wire        f_ce    = f_ext & (ck_in != f_pck);
    wire        f_se    = f_ce & (ck_in == ~(cfg[18] ^ cfg[19]));
    wire        f_de    = f_ce & (ck_in == (cfg[18] ^ cfg[19]));
    wire        f_fev   = f_ext & cfg[22] & ck_in & f_pck & (pin_in != f_prev);
    wire        f_abort = busy & f_fev;
    wire        f_adv   = f_ext ? (f_de & f_smp) : (f_ph == period - 16'd1);
    // last cycle of the transfer: timed = last phase of the last bit; EXTCLK = the drive edge
    // after the last bit's sample
    wire        f_xend  = busy & f_adv & (f_bi == width - 6'd1);
    wire        f_sarm_n = f_wstart | f_sarm;
    wire [31:0] f_sT_n   = f_wstart ? wdata : f_sT;
    wire        f_en_n   = f_wcfg ? wdata[31] : cfg[31];
    // a transfer starts at the end of this cycle (first bit driven at NOW + 1)
    wire        f_soe_n  = f_wwait ? wdata[2] : (f_soe & ~f_wstart);
    wire        f_start  = (~busy | f_xend | f_abort) & (tx_cnt != 3'd0 | f_push) & f_en_n &
                           ~f_soe_n &
                           (~f_sarm_n | f_reached(now + 32'd1, f_sT_n));
    wire        f_olate  = f_reached(now, wdata);              // OUT_AT time already reached
    wire        f_samp   = busy & (f_ext ? f_se : (f_ph == f_half));
    wire [5:0]  f_pos    = cfg[15] ? f_bi : width - 6'd1 - f_bi;
    wire [31:0] f_racc_n = f_samp ? (f_racc | ({31'd0, pin_in} << f_pos)) : f_racc;
    wire        f_rxpush = f_samp & (f_bi == width - 6'd1) & (cfg[9:5] != 5'd31);
    wire [1:0]  f_wc_n   = f_wwait ? wdata[1:0] : f_wc;
    wire        f_hit    = (f_wc_n == 2'd0 & ~pin_in) | (f_wc_n == 2'd1 & pin_in) |
                           (f_wc_n == 2'd2 & ~f_prev & pin_in) |
                           (f_wc_n == 2'd3 & f_prev & ~pin_in);
    // the timeout comes due in the cycle that is to*P cycles after the commit
    wire        f_wdue   = f_whas & (f_wper == f_wto - 16'd1) & (f_wcyc == period - 16'd1);
    // the watcher's condition is met in this cycle with start on event armed
    wire        f_evst   = (f_wwait | (f_wa & ~f_wd)) & f_hit & f_soe_n;
    wire        f_owrap  = f_woat & (now - wdata == 32'h7FFF_FFFF);   // OUT_AT at the wrap edge

    always @(posedge clk) begin
        if (!rst_n) begin
            f_lvl <= 1'b0; f_opend <= 1'b0; f_oV <= 1'b0; f_oT <= 32'd0; f_late <= 1'b0;
            f_sarm <= 1'b0; f_sT <= 32'd0;
            f_el <= 22'd0; f_ph <= 16'd0; f_bi <= 6'd0; f_xclean <= 1'b0; f_racc <= 32'd0;
            f_wa <= 1'b0; f_wd <= 1'b0; f_whas <= 1'b0; f_tout <= 1'b0; f_wc <= 2'd0;
            f_wn <= 32'd0; f_ev <= 32'd0; f_prev <= 1'b0; f_wto <= 16'd0;
            f_wcyc <= 16'd0; f_wper <= 16'd0; f_soe <= 1'b0; f_sev <= 1'b0;
            f_pck <= 1'b0; f_smp <= 1'b0; f_fs <= 1'b0; f_fp <= 1'b0;
        end else begin
            // external clock: edges, sampled flag, START / STOP flags (W1C, set wins)
            f_pck <= ck_in;
            if (f_wstat && wdata[11]) f_fs <= 1'b0;
            if (f_wstat && wdata[12]) f_fp <= 1'b0;
            if (f_fev && !pin_in) f_fs <= 1'b1;
            if (f_fev && pin_in) f_fp <= 1'b1;
            if (f_start) f_smp <= 1'b0;
            else if (f_samp) f_smp <= 1'b1;
            else if (busy && f_adv) f_smp <= 1'b0;
            // rest level and OUT_AT: the level shows in the cycle whose NOW == T, or in the
            // cycle after the commit when T was already reached (then LATE)
            if (f_wcfg) f_lvl <= wdata[16];
            if (f_opend && now + 32'd1 == f_oT) begin f_lvl <= f_oV; f_opend <= 1'b0; end
            if (f_woat) begin
                if (f_olate || now + 32'd1 == wdata) f_lvl <= out_val;
                else begin f_opend <= 1'b1; f_oT <= wdata; f_oV <= out_val; end
            end
            // LATE
            if (f_wstat && wdata[7]) f_late <= 1'b0;
            if (f_woat && f_olate) f_late <= 1'b1;
            if (f_start && f_sarm_n && now + 32'd1 != f_sT_n) f_late <= 1'b1;
            // START_AT
            if (f_wstart) begin f_sarm <= 1'b1; f_sT <= wdata; f_sev <= 1'b0; end
            if (f_start) begin f_sarm <= 1'b0; f_sev <= 1'b0; end
            // start on event: WAIT[2] arms it (a plain WAIT or a START_AT write cancels it); the
            // hit arms START_AT for the event cycle + PERIOD; a timeout keeps it armed
            f_soe <= f_soe_n;
            if (f_evst) begin
                f_soe <= 1'b0; f_sarm <= 1'b1; f_sT <= now + {16'd0, period}; f_sev <= 1'b1;
            end
            // transfer clock: bit f_bi, phase f_ph, f_el cycles since the start
            if (f_start) begin
                f_el <= 22'd0; f_ph <= 16'd0; f_bi <= 6'd0; f_xclean <= 1'b1; f_racc <= 32'd0;
            end else begin
                if (busy) begin
                    f_el <= f_el + 22'd1;
                    if (f_ext) begin
                        // bit index moves on a drive edge after the sample; f_ph = cycles since
                        // the start modulo PERIOD
                        if (f_adv) f_bi <= f_bi + 6'd1;
                        f_ph <= (f_ph == period - 16'd1) ? 16'd0 : f_ph + 16'd1;
                    end else if (f_ph == period - 16'd1) begin f_ph <= 16'd0; f_bi <= f_bi + 6'd1; end
                    else f_ph <= f_ph + 16'd1;
                end
                if (busy && f_wcfg) f_xclean <= 1'b0;
                f_racc <= f_racc_n;
            end
            // WAIT: first cycle (from the commit on) whose pin satisfies the condition, or
            // the commit cycle + to*P
            f_prev <= pin_in;
            if (f_wstat && wdata[8]) f_tout <= 1'b0;
            if (f_wwait) begin
                f_wa <= 1'b1; f_wd <= 1'b0; f_wc <= wdata[1:0]; f_tout <= 1'b0;
                f_whas <= wdata[31:16] != 16'd0; f_wto <= wdata[31:16];
                f_wn <= now; f_wcyc <= 16'd0; f_wper <= 16'd0;
            end else if (f_wa && !f_wd) begin
                if (f_wcyc == period - 16'd1) begin f_wcyc <= 16'd0; f_wper <= f_wper + 16'd1; end
                else f_wcyc <= f_wcyc + 16'd1;
            end
            if (f_wwait || (f_wa && !f_wd)) begin
                if (f_hit) begin
                    f_wd <= 1'b1; f_ev <= now;
                end else if (!f_wwait && f_wdue) begin
                    f_wd <= 1'b1; f_ev <= now; f_tout <= 1'b1;
                end
            end
        end
    end

    // ---------------------------------------------------------------- TX word tracking
    // One symbolic pushed word, picked by the solver: it sits at position f_tpos behind the
    // FIFO head, moves forward one place per transfer start, enters the shifter exactly once
    // (at position 0) and is shifted out bit by bit in order.
    (* anyseq *) wire f_pick_tx;
    reg [1:0]  f_tst;                 // 0 not picked, 1 in TX FIFO, 2 being shifted, 3 done
    reg [2:0]  f_tpos;
    reg [31:0] f_tw;
    always @(posedge clk) begin
        if (!rst_n) begin
            f_tst <= 2'd0; f_tpos <= 3'd0; f_tw <= 32'd0;
        end else case (f_tst)
            2'd0: if (f_pick_tx && f_push) begin
                      f_tw <= wdata;
                      if (f_start && tx_cnt == 3'd0) f_tst <= 2'd2;
                      else begin f_tst <= 2'd1; f_tpos <= tx_cnt - {2'd0, f_start}; end
                  end
            2'd1: if (f_start) begin
                      if (f_tpos == 3'd0) f_tst <= 2'd2;
                      else f_tpos <= f_tpos - 3'd1;
                  end
            2'd2: if (f_xend || f_abort) f_tst <= 2'd3;      // shifted out, or aborted (FRAME)
            default: ;
        endcase
    end

    // ---------------------------------------------------------------- RX word tracking
    (* anyseq *) wire f_pick_rx;
    reg [1:0]  f_rst;                 // 0 not picked, 1 in RX FIFO, 2 popped
    reg [2:0]  f_rpos;
    reg [31:0] f_rw;
    wire       f_rxfits = rx_cnt - {2'd0, f_pop} != 3'd4;
    // ---- edge capture (Plan 3 Task 2), spec side: with SNIFF (CFG[30] after this cycle's
    // write) the RX FIFO input is one word per in-pin change, {new level, NOW[30:0]}, and the
    // shifter's words are not pushed. f_rxin / f_rxw: what enters the FIFO by the spec.
    wire        f_sniff  = f_wcfg ? wdata[30] : cfg[30];
    wire        f_edge   = pin_in != f_prev;
    wire        f_rxin   = f_sniff ? f_edge : f_rxpush;
    wire [31:0] f_rxw    = f_sniff ? {pin_in, now[30:0]} : rx_word;
    always @(posedge clk) begin
        if (!rst_n) begin
            f_rst <= 2'd0; f_rpos <= 3'd0; f_rw <= 32'd0;
        end else case (f_rst)
            2'd0: if (f_pick_rx && f_rxin && f_rxfits) begin
                      f_rst <= 2'd1; f_rpos <= rx_cnt - {2'd0, f_pop}; f_rw <= f_rxw;
                  end
            2'd1: if (f_pop) begin
                      if (f_rpos == 3'd0) f_rst <= 2'd2;
                      else f_rpos <= f_rpos - 3'd1;
                  end
            default: ;
        endcase
    end

    // ---------------------------------------------------------------- assertions
    wire [5:0]  f_k     = f_bi + {5'd0, f_ext ? f_smp : (f_ph > f_half)}; // RX samples so far
    wire [1:0]  f_tidx  = tx_rd + f_tpos[1:0];
    wire [1:0]  f_ridx  = rx_rd + f_rpos[1:0];
    always @(*) if (f_past) begin
        // register ranges and FIFO counts
        assert (period >= 16'd2);
        assert (width >= 6'd1 && width <= 6'd32);
        assert (tx_cnt <= 3'd4 && rx_cnt <= 3'd4);
        assert (tx_wr == tx_rd + tx_cnt[1:0]);
        assert (rx_wr == rx_rd + rx_cnt[1:0]);
        // blocking accesses: exactly these four replay, with no side effect
        assert (ready == !((sel & we & woff == R_TX & tx_cnt == 3'd4) |
                           (sel & ~we & woff == R_RX & rx_cnt == 3'd0) |
                           (sel & we & woff == R_OUTAT & f_opend) |
                           (sel & ~we & woff == R_EVENT & f_wa & ~f_wd)));
        assert (push_tx == f_push);                  // no push when full
        assert (pop_rx == f_pop);                    // no pop when empty
        if (f_pop) assert (rx_cnt != 3'd0);
        // OUT_AT / rest level / LATE / START_AT
        assert (out_level == f_lvl);
        assert (oat_pending == f_opend);
        if (f_opend) assert (oat_time == f_oT && oat_val == f_oV && !f_reached(now, f_oT));
        assert (late == f_late);
        assert (start_armed == f_sarm);
        if (f_sarm) assert (start_time == f_sT);
        if (!busy) assert (data_out == out_level);
        assert (clk_out == (cfg[21] ? ~stretch : busy ? clk_out : cpol));
        // transfers: start exactly when the rules say, last exactly W*P cycles
        assert (can_start == f_start);
        if (busy) begin
            assert (f_ph < period && f_bi < width);
            if (f_ext) assert (smp == f_smp);
            assert (phase == f_ph && bitcnt == f_bi);
            assert (sample == f_samp);
        end
        // RX: a word is pushed after the last sample, built from the sampled bits
        assert (rx_done == f_rxpush);
        if (busy && f_xclean) begin
            // k = f_k samples so far; LSB first: they sit in bits W-k..W-1 of the shift
            // register (sample j at W-k+j); MSB first: in bits 0..k-1 (sample j at k-1-j)
            if (cfg[15]) assert (sh_rx == f_racc << (width - f_k) &&
                                 f_racc == sh_rx >> (width - f_k) && (sh_rx >> width) == 32'd0);
            else         assert (f_racc == sh_rx << (width - f_k) &&
                                 sh_rx == f_racc >> (width - f_k) && (sh_rx >> f_k) == 32'd0);
            if (rx_done) assert (rx_word == f_racc_n);
        end
        // TX tracked word
        if (f_tst == 2'd1) assert (f_tpos < tx_cnt && txq[f_tidx] == f_tw);
        if (f_tst == 2'd2) begin
            assert (busy);
            if (f_xclean) begin
                assert (data_out == f_tw[f_pos]);
                if (cfg[15]) assert (sh_tx == f_tw >> f_bi);
                else         assert (sh_tx == f_tw << f_bi);
            end
        end
        // RX tracked word: popped in order, with the value pushed
        if (f_rst == 2'd1) begin
            assert (f_rpos < rx_cnt && rxq[f_ridx] == f_rw);
            if (f_pop && f_rpos == 3'd0) assert (rdata == f_rw);
        end
        // WAIT
        assert (wait_armed == f_wa && wait_fired == f_wd && timed_out == f_tout);
        assert (event_time == f_ev);
        if (f_wa) assert (wait_cond == f_wc && wait_has_to == f_whas);
        if (f_wa && !f_wd && f_whas) begin
            assert (f_wper < f_wto && f_wcyc < period);
            assert (wait_tcnt == f_wto - f_wper && wait_pcnt == period - f_wcyc);
        end
        if (sel && !we && woff == R_EVENT && ready) assert (rdata == f_ev);
        // start on event; STATUS[10] = a WAIT is armed and has not fired
        assert (wait_soe == f_soe);
        if (wait_soe && !(sel && we && (woff == R_START || woff == R_WAIT))) assert (!can_start);
        if (sel && !we && woff == R_STATUS) assert (rdata[10] == (f_wa && !f_wd));
        assert (prev_in == f_prev);
    end

    // transitions
    always @(posedge clk) if (f_past && rst_n && $past(rst_n)) begin
        // the transfer runs without a gap for exactly W*P cycles
        if ($past(busy) && !$past(f_xend) && !$past(f_abort)) assert (busy && !$past(can_start));
        if (!$past(busy) && busy) assert ($past(can_start));
        // while shifting, the out pin changes only at a bit boundary, the clock pin only at
        // a bit boundary or half way through the bit
        if (busy && !cfg[21] && f_ph != 16'd0 && !$past(f_wcfg))
            assert (data_out == $past(data_out));
        if (busy && !cfg[21] && !$past(cfg[21]) && f_ph != 16'd0 && f_ph != f_half &&
            !$past(f_wcfg))
            assert (clk_out == $past(clk_out));
        // EXTCLK: the out pin changes only after a drive edge that followed the bit's sample
        // (or by the start of a word), never at a sample edge or between edges
        if (busy && $past(busy) && cfg[21] && !$past(f_wcfg) && !$past(f_adv) &&
            !$past(f_start))
            assert (data_out == $past(data_out));
        // the rest level changes only by a CFG write or an OUT_AT coming due
        if (out_level != $past(out_level))
            assert ($past(f_wcfg) || ($past(f_opend) && now == $past(f_oT)) ||
                    ($past(f_woat) && ($past(f_olate) || now == $past(wdata))));
        // LATE rises only for a late OUT_AT or a START_AT start that missed its time
        if (late && !$past(late))
            assert (($past(f_woat) && $past(f_olate)) ||
                    ($past(f_start) && $past(f_sarm_n) && now != $past(f_sT_n)));
        // an armed start never comes early
        if ($past(f_start) && $past(f_sarm_n)) assert (f_reached(now, $past(f_sT_n)));
        // start on event: the event cycle E arms START_AT for exactly E + PERIOD, and EVENT_TIME
        // reads E
        if ($past(f_evst))
            assert (start_armed && start_time == $past(now) + {16'd0, $past(period)} &&
                    event_time == $past(now) && wait_fired && !wait_soe);
        // a late OUT_AT (including the wrap edge) shows its level in the very next cycle
        if ($past(f_woat) && $past(f_olate)) assert (!oat_pending && out_level == $past(out_val));
    end

    // ---------------------------------------------------------------- edge capture
    // Each FIFO word pushed while sniffing is a real edge of the in pin at that NOW (the
    // tracked-word check above proves the popped value is f_rxw = {level, NOW[30:0]} of the
    // push cycle), and no edge is lost unless RX_OVERFLOW is raised.
    always @(*) if (f_past) begin
        assert (rx_push == f_rxin);
        if (f_rxin) assert (rx_wdata == f_rxw);
        if (f_sniff) assert (rx_push == (pin_in != prev_in));
    end
    always @(posedge clk) if (f_past && rst_n && $past(rst_n)) begin
        // the FIFO level counts exactly the accepted pushes and the pops
        assert (rx_cnt == $past(rx_cnt) - {2'd0, $past(f_pop)} +
                          {2'd0, $past(f_rxin && f_rxfits)});
        // a push that did not fit raises RX_OVERFLOW (even with a same-cycle W1C)
        if ($past(f_rxin && !f_rxfits)) assert (rx_ovf);
        // RX_OVERFLOW rises only for a dropped push, falls only by writing 1 to STATUS[9]
        if (rx_ovf && !$past(rx_ovf)) assert ($past(f_rxin && !f_rxfits));
        if (!rx_ovf && $past(rx_ovf)) assert ($past(f_wstat && wdata[9]));
    end

    // ---------------------------------------------------------------- external clock
    // (Plan 3 Task 3) prev_ck tracks the clock pin; the START / STOP flags rise exactly for a
    // framing event of that polarity and fall only by W1C; a framing event aborts the transfer;
    // stretching: rises only at a drive edge that leaves the port without a transfer, holds
    // while the port has no word, falls only when a transfer has run PERIOD/2 cycles.
    always @(*) if (f_past) begin
        assert (prev_ck == f_pck);
        assert (fl_start == f_fs && fl_stop == f_fp);
        if (sel && !we && woff == R_STATUS) assert (rdata[12:11] == {f_fp, f_fs});
        if (f_fev) assert (!s_edge && !d_edge);            // a framing cycle is not an edge
    end
    always @(posedge clk) if (f_past && rst_n && $past(rst_n)) begin
        if (stretch) assert ($past(cfg[21]));
        if (stretch && !$past(stretch)) assert ($past(f_de) && !busy);
        if ($past(stretch) && $past(cfg[21]) && !busy) assert (stretch);
        if (!stretch && $past(stretch) && $past(cfg[21]))
            assert ($past(busy) && $past(f_ph) == $past(f_half) && busy);
        if ($past(f_abort)) assert (!busy || $past(f_start));
        if ($past(f_abort) && busy) assert (f_ph == 16'd0 && f_bi == 6'd0);
        if (fl_start && !$past(fl_start)) assert ($past(f_fev) && !$past(pin_in));
        if (fl_stop && !$past(fl_stop)) assert ($past(f_fev) && $past(pin_in));
    end

`ifdef F_ARITH
    // Absolute-time forms of the two counting rules, with multiplications (nonlinear, so
    // checked by BMC only; the unbounded proof covers the counter forms above):
    //   a transfer lasts exactly WIDTH*PERIOD cycles; a WAIT timeout fires at commit + to*P.
    wire [21:0] f_len = {16'd0, width} * {6'd0, period};
    always @(*) if (f_past && busy && !cfg[21]) begin
        assert (f_el < f_len);
        if (f_xend) assert (f_el == f_len - 22'd1);
    end
    always @(posedge clk) if (f_past && rst_n && $past(rst_n))
        if (f_tout && !$past(f_tout))
            assert (f_ev == $past(f_wn) + {16'd0, $past(f_wto)} * {16'd0, period});
`endif

    // ---------------------------------------------------------------- covers (non-vacuity)
    always @(posedge clk) if (f_past && rst_n && $past(rst_n)) begin
        // OUT_AT on time (pending >= 2 cycles) and late
        cover ($past(f_opend) && !f_opend && out_level != $past(out_level));
        cover ($past(f_woat) && $past(f_olate) && late);
        // START_AT exactly on time, and late
        cover ($past(f_start) && $past(f_sarm_n) && now == $past(f_sT_n) && !late);
        cover ($past(f_start) && $past(f_sarm_n) && late && !$past(late));
        // TX FIFO full and a push replayed; back-to-back transfers
        cover (sel && we && woff == R_TX && tx_cnt == 3'd4 && !ready);
        cover (can_start && busy);
        // tracked TX word fully shifted out (two bits or more), MSB and LSB first
        cover (f_tst == 2'd2 && f_xend && f_xclean && width >= 6'd2 && !cfg[15]);
        cover (f_tst == 2'd2 && f_xend && f_xclean && width >= 6'd2 && cfg[15]);
        // data and clock pins changing while shifting
        cover (busy && $past(busy) && data_out != $past(data_out) && f_bi != 6'd0);
        cover (busy && f_ph == f_half && clk_out != $past(clk_out));
        // tracked RX word popped (two bits or more); RX pop replayed; RX overflow
        cover (f_rst == 2'd1 && f_rpos == 3'd0 && f_pop && width >= 6'd2);
        cover (f_rst == 2'd1 && f_rpos == 3'd1);
        cover (sel && !we && woff == R_RX && rx_cnt == 3'd0 && !ready);
        cover (rx_ovf);
        // edge capture: a captured edge word popped (falling and rising), overflow while
        // sniffing, an edge in the cycle of the CFG write that sets SNIFF
        cover (f_rst == 2'd1 && f_rpos == 3'd0 && f_pop && cfg[30] && !f_rw[31]);
        cover (f_rst == 2'd1 && f_rpos == 3'd0 && f_pop && cfg[30] && f_rw[31]);
        cover ($past(f_sniff && f_edge && !f_rxfits) && rx_ovf && !$past(rx_ovf));
        cover ($past(f_wcfg && wdata[30] && !cfg[30] && f_edge) && rx_cnt == 3'd1);
        // WAIT: each condition hit after the commit cycle, the timeout, EVENT_TIME replay
        cover ($past(f_wa && !f_wd && !f_wwait) && f_wd && !f_tout && f_wc == 2'd2);
        cover ($past(f_wa && !f_wd && !f_wwait) && f_wd && !f_tout && f_wc == 2'd3);
        cover ($past(f_wa && !f_wd && !f_wwait) && f_wd && !f_tout && f_wc == 2'd0);
        cover ($past(f_wa && !f_wd && !f_wwait) && f_wd && !f_tout && f_wc == 2'd1);
        cover (f_tout && f_wto == 16'd1 && period == 16'd3);
        cover (f_tout && f_wto == 16'd2);
        cover (sel && !we && woff == R_EVENT && !ready);
        // start on event: a transfer started exactly at E + P (no LATE); words held while
        // armed, still held after a timeout; STATUS[10] read as 1; OUT_AT at the wrap edge
        cover ($past(f_start && f_sev && !f_wstart) && now == $past(f_sT) && !late &&
               $past(tx_cnt) != 3'd0);
        cover (f_soe && tx_cnt != 3'd0 && !busy && f_wa && !f_wd);
        cover (f_soe && f_wd && f_tout && tx_cnt != 3'd0 && !busy);
        cover (sel && !we && woff == R_STATUS && rdata[10]);
        cover ($past(f_owrap) && out_level != $past(out_level));
        // external clock: a tracked word fully shifted in on clock edges (two bits or more),
        // a drive edge before the sample (ignored), stretch set and released, both framing
        // flags, an abort followed by a queued word, back-to-back EXTCLK words
        cover (cfg[21] && f_rst == 2'd1 && f_rpos == 3'd0 && f_pop && width >= 6'd2);
        cover (cfg[21] && busy && f_de && !f_smp && f_bi == 6'd0);
        cover (stretch && !$past(stretch));
        cover (!stretch && $past(stretch) && busy);
        cover (fl_start && !$past(fl_start));
        cover (fl_stop && !$past(fl_stop));
        cover ($past(f_abort) && busy);
        cover (cfg[21] && $past(f_xend) && busy && $past(busy));
    end
`endif
endmodule
