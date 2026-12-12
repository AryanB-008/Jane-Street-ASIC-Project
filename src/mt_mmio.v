// mt_mmio: core-side memory-mapped registers (Plan 1): thread control, GPIO, timebase.
// Accesses arrive in the core's W stage. Writes take effect at the end of that cycle.
// WAIT_UNTIL is the only blocking register: `ready` is low while NOW has not reached the
// value being written, and the core then replays the store.
`default_nettype none
module mt_mmio #(
    parameter IAW = 10                    // IMEM word-address width (START_PC is masked to it)
) (
    input  wire           clk,
    input  wire           rst_n,
    // core access port
    input  wire           valid,
    input  wire           we,
    /* verilator lint_off UNUSEDSIGNAL */   // byte offset: accesses are word-decoded
    input  wire [15:0]    addr,
    /* verilator lint_on UNUSEDSIGNAL */
    input  wire [31:0]    wdata,
    input  wire [3:0]     wmask,
    output reg  [31:0]    rdata,
    output wire           ready,
    // thread control
    output wire [3:0]     thr_start,      // pulse: start these threads at start_pc
    output wire [4*IAW-1:0] start_pc,     // word index per thread
    input  wire [3:0]     running,
    // timebase
    output reg  [31:0]    now,
    // GPIO
    output reg  [19:0]    gpio_out,
    output reg  [7:0]     gpio_oe,
    input  wire [19:0]    gpio_in
);
    // word addresses (byte address >> 2) inside the 64 KB MMIO window
    localparam [13:0] A_THREAD_ENABLE = 14'h000,   // 0x2000_0000
                      A_GPIO_OUT      = 14'h040,   // 0x2000_0100
                      A_GPIO_OE       = 14'h041,   // 0x2000_0104
                      A_GPIO_IN       = 14'h042,   // 0x2000_0108
                      // write-1-to-set / write-1-to-clear aliases (write-only, read 0)
                      A_GPIO_OUT_SET  = 14'h044,   // 0x2000_0110
                      A_GPIO_OUT_CLR  = 14'h045,   // 0x2000_0114
                      A_GPIO_OE_SET   = 14'h046,   // 0x2000_0118
                      A_GPIO_OE_CLR   = 14'h047,   // 0x2000_011C
                      A_NOW           = 14'h080,   // 0x2000_0200
                      A_WAIT_UNTIL    = 14'h081;   // 0x2000_0204

    wire [13:0] wa = addr[15:2];
    wire [31:0] bm = {{8{wmask[3]}}, {8{wmask[2]}}, {8{wmask[1]}}, {8{wmask[0]}}};
    wire [31:0] wv = wdata & bm;                       // written bytes, unwritten bytes as 0
    wire        wr = valid & we;
    wire        sel_spc = wa[13:2] == 12'h001;         // 0x10..0x1C: START_PC[0..3]

    reg [IAW-1:0] spc [0:3];
    genvar g;
    generate
        for (g = 0; g < 4; g = g + 1) begin : g_spc
            assign start_pc[g*IAW +: IAW] = spc[g];
        end
    endgenerate

    // WAIT_UNTIL: ready once (int32)(now - value) >= 0
    /* verilator lint_off UNUSEDSIGNAL */   // only the sign bit matters
    wire [31:0] wait_diff = now - wv;
    /* verilator lint_on UNUSEDSIGNAL */
    assign ready = ~(wr & wa == A_WAIT_UNTIL) | ~wait_diff[31];

    assign thr_start = (wr & wa == A_THREAD_ENABLE) ? (wv[3:0] & ~running) : 4'd0;

    // Byte-lane merge of a write into an old value. All inputs are arguments on purpose:
    // Icarus re-evaluates a function call in a continuous assignment only when its arguments
    // change, not when module signals read inside the function do.
    function [31:0] merge(input [31:0] old, input [31:0] mask, input [31:0] val);
        merge = (old & ~mask) | val;
    endfunction

    // START_PC as a byte address, masked to IMEM
    wire [31:0] spc_word = {{(30-IAW){1'b0}}, spc[wa[1:0]], 2'b00};
    /* verilator lint_off UNUSEDSIGNAL */   // only the register's own width is kept
    wire [31:0] spc_new  = merge(spc_word, bm, wv);
    wire [31:0] gpo_new  = merge({12'd0, gpio_out}, bm, wv);
    wire [31:0] oe_new   = merge({24'd0, gpio_oe}, bm, wv);
    /* verilator lint_on UNUSEDSIGNAL */

    integer i;
    always @(posedge clk) begin
        if (!rst_n) begin
            now <= 32'd0;
            gpio_out <= 20'd0;
            gpio_oe <= 8'd0;
            for (i = 0; i < 4; i = i + 1) spc[i] <= {IAW{1'b0}};
        end else begin
            now <= now + 32'd1;
            if (wr) begin
                if (wa == A_GPIO_OUT) gpio_out <= gpo_new[19:0];
                if (wa == A_GPIO_OE)  gpio_oe  <= oe_new[7:0];
                // unwritten bytes of wv are 0: they change nothing
                if (wa == A_GPIO_OUT_SET) gpio_out <= gpio_out | wv[19:0];
                if (wa == A_GPIO_OUT_CLR) gpio_out <= gpio_out & ~wv[19:0];
                if (wa == A_GPIO_OE_SET)  gpio_oe  <= gpio_oe | wv[7:0];
                if (wa == A_GPIO_OE_CLR)  gpio_oe  <= gpio_oe & ~wv[7:0];
                if (sel_spc)          spc[wa[1:0]] <= spc_new[IAW+1:2];
            end
        end
    end

    always @(*) begin
        rdata = 32'd0;
        if (sel_spc) rdata = spc_word;
        else case (wa)
            A_THREAD_ENABLE: rdata = {28'd0, running};
            A_GPIO_OUT:      rdata = {12'd0, gpio_out};
            A_GPIO_OE:       rdata = {24'd0, gpio_oe};
            A_GPIO_IN:       rdata = {12'd0, gpio_in};
            A_NOW:           rdata = now;
            default:         rdata = 32'd0;
        endcase
    end

`ifdef FORMAL
    // ---------------------------------------------------------------- formal properties
    // (formal/mmio.sby) Not synthesized.
    reg f_past;
    initial f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    initial assume (!rst_n);
    wire f_wait = valid && we && addr[15:2] == A_WAIT_UNTIL;
    always @(*) begin
        // WAIT_UNTIL: ready exactly when NOW has reached the value, i.e. the distance from the
        // value forward to NOW is less than half the counter range
        if (f_wait) assert (ready == ((now - wv) < 32'h8000_0000));
        else        assert (ready);
        // a thread is only ever started by a THREAD_ENABLE write, and never while running
        assert ((thr_start & running) == 4'd0);
        if (thr_start != 4'd0) assert (valid && we && addr[15:2] == A_THREAD_ENABLE);
    end
    always @(posedge clk) if (f_past && rst_n && $past(rst_n)) begin
        assert (now == $past(now) + 32'd1);
        if (gpio_out != $past(gpio_out))
            assert ($past(valid && we && (addr[15:2] == A_GPIO_OUT ||
                                          addr[15:2] == A_GPIO_OUT_SET ||
                                          addr[15:2] == A_GPIO_OUT_CLR)));
        if (gpio_oe != $past(gpio_oe))
            assert ($past(valid && we && (addr[15:2] == A_GPIO_OE ||
                                          addr[15:2] == A_GPIO_OE_SET ||
                                          addr[15:2] == A_GPIO_OE_CLR)));
        // set/clear aliases: exactly the written 1 bits change, to 1 (set) or 0 (clear)
        if ($past(valid && we && addr[15:2] == A_GPIO_OUT_SET))
            assert (gpio_out == ($past(gpio_out) | $past(wv[19:0])));
        if ($past(valid && we && addr[15:2] == A_GPIO_OUT_CLR))
            assert (gpio_out == ($past(gpio_out) & ~$past(wv[19:0])));
        if ($past(valid && we && addr[15:2] == A_GPIO_OE_SET))
            assert (gpio_oe == ($past(gpio_oe) | $past(wv[7:0])));
        if ($past(valid && we && addr[15:2] == A_GPIO_OE_CLR))
            assert (gpio_oe == ($past(gpio_oe) & ~$past(wv[7:0])));
    end
`endif
endmodule
