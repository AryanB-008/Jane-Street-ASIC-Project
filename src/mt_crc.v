// mt_crc: bit-serial CRC unit (Plan 2, Task 7). One message bit per cycle at most.
//
// Registers (writes take effect at the end of the cycle):
//   cfg   [4:0] width-1 (w = 1..32), [5] reflected (LSB-first), [8:7] feed select
//         (0 off, 1 TX, 2 RX; only stored here, the port uses it). Bit 6 reads as 0.
//   poly  polynomial without the x^w term (bits at and above w are ignored). Normal mode:
//         normal form (e.g. 0x04C11DB7 for CRC-32). Reflected mode: already bit-reversed over
//         w bits by software (e.g. 0xEDB88320 for CRC-32, 0xA001 for CRC-16/USB); the
//         hardware has no reversal network (mt_crc_config in sw/include/metronome.h does it)
//   value running CRC; a write initializes it
// Update for one bit, with mask = (1 << w) - 1:
//   normal:    fb = value[w-1] ^ bit; value' = ((value << 1) ^ (fb ? poly  : 0)) & mask
//   reflected: fb = value[0]   ^ bit; value' = ((value >> 1) ^ (fb ? poly  : 0)) & mask
// A VALUE write in the same cycle as a bit wins over the bit. VALUE is always seen masked to
// the current width: the register is masked when written or stepped, and the output is masked
// again so that narrowing the width never shows stale high bits. A CFG write alone does not
// touch the register, so after widening, bits left from before can show: software writes
// VALUE after CFG. The final XOR/complement and
// any output reflection are done in software.
`default_nettype none
module mt_crc (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        cfg_we,
    /* verilator lint_off UNUSEDSIGNAL */   // bit 6 is reserved (reads as 0)
    input  wire [8:0]  cfg_wdata,
    /* verilator lint_on UNUSEDSIGNAL */
    output wire [8:0]  cfg,
    input  wire        poly_we,
    input  wire [31:0] poly_wdata,
    output wire [31:0] poly,
    input  wire        val_we,
    input  wire [31:0] val_wdata,
    output wire [31:0] value,
    input  wire        bit_valid,
    input  wire        bit_in
);
    reg [4:0]  wm1;          // width - 1
    reg        refl;
    reg [1:0]  feed;
    reg [31:0] poly_r;
    reg [31:0] val_r;

    assign cfg   = {feed, 1'b0, refl, wm1};
    assign poly  = poly_r;

    // mask(w): bit i set for i <= w-1. All inputs are arguments (Icarus, see mt_mmio).
    function [31:0] wmask(input [4:0] m1);
        wmask = 32'hFFFF_FFFF >> ~m1;          // ~m1 = 31 - (w-1)
    endfunction

    wire [31:0] mask  = wmask(wm1);
    wire [31:0] cur   = val_r & mask;
    assign value = cur;

    wire        top   = cur[wm1];                          // value[w-1]
    wire        fb    = (refl ? cur[0] : top) ^ bit_in;
    wire [31:0] nxt   = (refl ? (cur >> 1) : (cur << 1)) ^ (fb ? poly_r : 32'd0);

    always @(posedge clk) begin
        if (!rst_n) begin
            wm1    <= 5'd0;
            refl   <= 1'b0;
            feed   <= 2'd0;
            poly_r <= 32'd0;
            val_r  <= 32'd0;
        end else begin
            if (cfg_we) begin
                wm1  <= cfg_wdata[4:0];
                refl <= cfg_wdata[5];
                feed <= cfg_wdata[8:7];
            end
            if (poly_we) poly_r <= poly_wdata;
            if (val_we)         val_r <= val_wdata & mask;
            else if (bit_valid) val_r <= nxt & mask;
        end
    end

`ifdef FORMAL
    // ---------------------------------------------------------------- formal properties
    // (formal/crc.sby) Not synthesized. A reference CRC written differently: the generator
    // as a 33-bit polynomial (x^w / x^0 term included), XOR before the shift in reflected
    // mode, and a per-bit loop, for every width.
    reg f_past;
    initial f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    initial assume (!rst_n);

    // Next value for one message bit, computed bit by bit.
    //   normal:    G = x^w + poly (33 bits, G[w] = 1);
    //              t = value*x; if (t[w] ^ bit) t ^= G;                     result = t[w-1:0]
    //   reflected: poly is the generator already mirrored over w bits, so the mirrored
    //              (w+1)-bit generator is g = {poly, 1} (g[0] = 1, g[k] = poly[k-1]);
    //              t = value; if (t[0] ^ bit) t ^= g; result = t >> 1      (bit 0 drops out)
    function [31:0] f_step(input [31:0] v, input [31:0] p, input [4:0] m1, input r,
                           input b);
        reg [32:0] g, t, gr;
        reg        f;
        integer    k, w;
        begin
            w = m1 + 1;
            g = 33'd0;
            for (k = 0; k < 33; k = k + 1)
                if (k < w)       g[k] = p[k];
                else if (k == w) g[k] = 1'b1;
            gr = 33'd0;                                // constant indices only
            gr[0] = 1'b1;
            for (k = 1; k < 33; k = k + 1)
                if (k <= w) gr[k] = p[k - 1];
            t = 33'd0;
            for (k = 0; k < 32; k = k + 1)
                if (k < w) t[k] = v[k];
            if (!r) begin
                t = t << 1;
                f = 1'b0;
                for (k = 0; k < 33; k = k + 1) if (k == w) f = t[k] ^ b;
                if (f) t = t ^ g;
                // t[w] is now b (unused); keep bits below w
                f_step = 32'd0;
                for (k = 0; k < 32; k = k + 1) if (k < w) f_step[k] = t[k];
            end else begin
                f = t[0] ^ b;
                if (f) t = t ^ gr;
                f_step = 32'd0;
                for (k = 0; k < 32; k = k + 1) if (k < w) f_step[k] = t[k + 1];
            end
        end
    endfunction

    function [31:0] f_mask(input [4:0] m1);
        integer k;
        begin
            f_mask = 32'd0;
            for (k = 0; k < 32; k = k + 1) if (k <= m1) f_mask[k] = 1'b1;
        end
    endfunction

    // shadow model of all registers
    reg [8:0]  f_cfg;
    reg [31:0] f_poly, f_val;
    always @(posedge clk) begin
        if (!rst_n) begin
            f_cfg <= 9'd0; f_poly <= 32'd0; f_val <= 32'd0;
        end else begin
            if (cfg_we)  f_cfg  <= cfg_wdata & 9'h1BF;
            if (poly_we) f_poly <= poly_wdata;
            if (val_we)
                f_val <= val_wdata & f_mask(f_cfg[4:0]);
            else if (bit_valid)
                f_val <= f_step(f_val & f_mask(f_cfg[4:0]), f_poly, f_cfg[4:0], f_cfg[5],
                                bit_in);
        end
    end

    always @(*) if (f_past) begin
        assert (cfg == f_cfg);
        assert (poly == f_poly);
        assert (value == (f_val & f_mask(f_cfg[4:0])));
        assert (val_r == f_val);                       // internal register, for induction
    end
    // nothing changes without a write or a bit
    always @(posedge clk) if (f_past && rst_n && $past(rst_n)) begin
        if (!$past(val_we) && !$past(bit_valid)) assert (val_r == $past(val_r));
        if (!$past(cfg_we))  assert (cfg == $past(cfg));
        if (!$past(poly_we)) assert (poly == $past(poly));
    end
    // reachability of the interesting cases
    always @(posedge clk) if (f_past && rst_n) begin
        cover (refl && wm1 == 5'd31 && bit_valid && value != 32'd0);
        cover (!refl && wm1 == 5'd4 && bit_valid && value[4]);
    end
`endif
endmodule
