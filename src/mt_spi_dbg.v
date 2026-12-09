// mt_spi_dbg: SPI target for loading memories and debugging (Plan 1, Task 6).
//
// SPI mode 0, MSB first, frames delimited by CS_n. All SPI pins are synchronized into `clk`
// (no second clock domain), so SCK must be at most clk/4.
//   WRITE 0x02: cmd, addr[23:16], addr[15:8], addr[7:0], data bytes...
//   READ  0x03: cmd, addr[23:16], addr[15:8], addr[7:0], dummy byte, then data on MISO...
// The address auto-increments by one byte per data byte. Words are little-endian.
// Address space: 0x00_0000 IMEM, 0x40_0000 DMEM, 0x80_0000 debug registers.
// Memory bytes are written one at a time (a frame cut short loses at most the partial byte).
// Debug registers are written as whole words when byte lane 3 arrives.
// IMEM/DMEM are only accessible while every thread is stopped and the pipeline is empty
// (mem_ok); otherwise writes are dropped and reads return 0.
//
// MISO changes right after each detected SCK rising edge (after the host has sampled), so the
// next bit has a full SCK period to settle; this is what lets SCK run up to clk/4.
`default_nettype none
module mt_spi_dbg #(
    parameter IAW = 10
) (
    input  wire             clk,
    input  wire             rst_n,
    // pins (asynchronous)
    input  wire             sck,
    input  wire             cs_n,
    input  wire             mosi,
    output wire             miso,
    // memory port (one-cycle requests; read data the next cycle)
    input  wire             mem_ok,
    output reg              mem_req,
    output reg              mem_we,
    output reg              mem_dmem,     // 0 = IMEM, 1 = DMEM
    output reg  [11:0]      mem_addr,     // word address (upper bits ignored by smaller memories)
    output reg  [3:0]       mem_wmask,
    output reg  [31:0]      mem_wdata,
    input  wire [31:0]      imem_rdata,
    input  wire [31:0]      dmem_rdata,
    // core debug
    input  wire [3:0]       running,
    input  wire [11:0]      status,
    input  wire [4*IAW-1:0] dbg_pc,
    output reg              dbg_run_we,
    output reg  [3:0]       dbg_run_mask,
    output reg  [3:0]       dbg_step,
    output reg  [3:0]       dbg_pc_we,
    output reg  [IAW-1:0]   dbg_pc_wdata,
    output reg              dbg_rf_req,
    output reg              dbg_rf_we,
    output reg  [1:0]       dbg_rf_hart,
    output reg  [3:0]       dbg_rf_idx,
    output reg  [31:0]      dbg_rf_wdata,
    input  wire             dbg_rf_done,
    input  wire [31:0]      dbg_rf_rdata
);
    localparam [7:0] CMD_WRITE = 8'h02, CMD_READ = 8'h03;
    localparam [31:0] ID_VALUE = 32'h4D54_0001;      // "MT", version 1

    // ------------------------------------------------------------ synchronizers
    reg [2:0] sck_s;
    reg [1:0] cs_s;
    reg [1:0] mosi_s;
    always @(posedge clk) begin
        if (!rst_n) begin
            sck_s  <= 3'b000;
            cs_s   <= 2'b11;
            mosi_s <= 2'b00;
        end else begin
            sck_s  <= {sck_s[1:0], sck};
            cs_s   <= {cs_s[0], cs_n};
            mosi_s <= {mosi_s[0], mosi};
        end
    end
    wire active   = ~cs_s[1];
    wire sck_rise = active & sck_s[1] & ~sck_s[2];
    wire bit_in   = mosi_s[1];

    // ------------------------------------------------------------ byte assembly
    reg [2:0]  bit_cnt;
    reg [6:0]  rx;
    reg [2:0]  byte_idx;        // 0 cmd, 1..3 address, 4 first data (write) / dummy (read), 5+
    reg [7:0]  cmd;
    reg [23:0] addr;
    reg [7:0]  tx;
    reg [23:0] wacc;            // bytes 0..2 of the debug word being assembled
    reg [31:0] rd_word;         // word the read stream is serving bytes from
    reg        fetch_req;       // start fetching rd_word at `addr`
    reg [1:0]  fetch_state;     // 0 idle, 1 SRAM read issuing, 3 SRAM data valid, 2 register

    assign miso = tx[7];

    wire       byte_done = sck_rise & bit_cnt == 3'd7;
    wire [7:0] byte_in   = {rx, bit_in};
    wire       in_data   = byte_idx == 3'd4 | byte_idx == 3'd5;   // saturates at 5

    // region decode of the current address
    wire [1:0] region   = addr[23:22];               // 0 IMEM, 1 DMEM, 2 debug
    wire       is_mem   = ~region[1];
    wire [9:0] dbg_word = addr[11:2];                // debug register word offset
    wire       dbg_is_reg = dbg_word[9:6] == 4'b0001; // 0x100..0x1FC: DBG_REG[h][r]

    function [7:0] lane(input [31:0] w, input [1:0] b);
        lane = w[8*b +: 8];
    endfunction

    // debug registers that read without waiting
    reg [31:0] dbg_rdata;
    always @(*) begin
        dbg_rdata = 32'd0;
        case (dbg_word)
            10'h000: dbg_rdata = {28'd0, running};                                    // CTRL
            10'h004, 10'h005, 10'h006, 10'h007:
                     dbg_rdata = {{(30-IAW){1'b0}}, dbg_pc[dbg_word[1:0]*IAW +: IAW], 2'b00};
            10'h008: dbg_rdata = {20'd0, status};                                     // STATUS
            10'h00C: dbg_rdata = ID_VALUE;                                            // ID
            default: dbg_rdata = 32'd0;
        endcase
    end

    wire [31:0] wword = {byte_in, wacc};             // word completed by this byte (lane 3)

    always @(posedge clk) begin
        // single-cycle strobes
        mem_req    <= 1'b0;
        dbg_run_we <= 1'b0;
        dbg_step   <= 4'd0;
        dbg_pc_we  <= 4'd0;
        dbg_rf_req <= 1'b0;
        fetch_req  <= 1'b0;
        if (!rst_n || !active) begin
            bit_cnt     <= 3'd0;
            byte_idx    <= 3'd0;
            tx          <= 8'd0;
            fetch_state <= 2'd0;
            if (!rst_n) begin
                cmd  <= 8'd0;
                addr <= 24'd0;
            end
        end else begin
            if (sck_rise) begin
                bit_cnt <= bit_cnt + 3'd1;
                rx      <= {rx[5:0], bit_in};
                tx      <= {tx[6:0], 1'b0};
            end
            if (byte_done) begin
                if (byte_idx != 3'd5) byte_idx <= byte_idx + 3'd1;
                case (byte_idx)
                    3'd0: cmd <= byte_in;
                    3'd1: addr[23:16] <= byte_in;
                    3'd2: addr[15:8]  <= byte_in;
                    3'd3: begin
                        addr[7:0] <= byte_in;
                        if (cmd == CMD_READ) fetch_req <= 1'b1;   // word for the first data byte
                    end
                    default: ;
                endcase
                // ---- write data
                if (cmd == CMD_WRITE && in_data) begin
                    addr <= addr + 24'd1;
                    if (is_mem) begin
                        if (mem_ok) begin
                            mem_req   <= 1'b1;
                            mem_we    <= 1'b1;
                            mem_dmem  <= region[0];
                            mem_addr  <= addr[13:2];
                            mem_wmask <= 4'b0001 << addr[1:0];
                            mem_wdata <= {4{byte_in}};
                        end
                    end else begin
                        wacc <= wword[31:8];
                        if (addr[1:0] == 2'd3) begin
                            if (dbg_is_reg) begin
                                dbg_rf_req   <= 1'b1;
                                dbg_rf_we    <= 1'b1;
                                dbg_rf_hart  <= dbg_word[5:4];
                                dbg_rf_idx   <= dbg_word[3:0];
                                dbg_rf_wdata <= wword;
                            end else case (dbg_word)
                                10'h000: begin dbg_run_we <= 1'b1; dbg_run_mask <= wword[3:0]; end
                                10'h001: dbg_step <= wword[3:0];
                                10'h004, 10'h005, 10'h006, 10'h007: begin
                                    dbg_pc_we[dbg_word[1:0]] <= 1'b1;
                                    dbg_pc_wdata <= wword[IAW+1:2];
                                end
                                default: ;
                            endcase
                        end
                    end
                end
                // ---- read data: byte 4 is the dummy; serve bytes from rd_word from then on
                if (cmd == CMD_READ && in_data) begin
                    tx   <= lane(rd_word, addr[1:0]);
                    addr <= addr + 24'd1;
                    if (addr[1:0] == 2'd3) fetch_req <= 1'b1;      // next word
                end
            end

            // ---- fetch rd_word at `addr` (address already advanced when re-fetching)
            case (fetch_state)
                2'd0: if (fetch_req) begin
                    if (is_mem) begin
                        if (mem_ok) begin
                            mem_req  <= 1'b1;
                            mem_we   <= 1'b0;
                            mem_dmem <= region[0];
                            mem_addr <= addr[13:2];
                            fetch_state <= 2'd1;
                        end else rd_word <= 32'd0;
                    end else if (dbg_is_reg) begin
                        dbg_rf_req  <= 1'b1;
                        dbg_rf_we   <= 1'b0;
                        dbg_rf_hart <= dbg_word[5:4];
                        dbg_rf_idx  <= dbg_word[3:0];
                        fetch_state <= 2'd2;
                    end else rd_word <= dbg_rdata;
                end
                2'd1: fetch_state <= 2'd3;     // mem_req (registered) is at the SRAM now
                2'd3: begin                    // SRAM output valid the cycle after its read
                    rd_word <= mem_dmem ? dmem_rdata : imem_rdata;
                    fetch_state <= 2'd0;
                end
                2'd2: if (dbg_rf_done) begin
                    rd_word <= dbg_rf_rdata;
                    fetch_state <= 2'd0;
                end
            endcase
        end
    end

`ifdef FORMAL
    // ---------------------------------------------------------------- formal properties
    // (formal/spi_dbg.sby) Not synthesized.
    reg f_past;
    initial f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    initial assume (!rst_n);
    reg [1:0] f_cs_high;       // cycles CS_n has been high at the pin, saturating
    always @(posedge clk)
        if (!rst_n || !cs_n) f_cs_high <= 2'd0;
        else if (f_cs_high != 2'd3) f_cs_high <= f_cs_high + 2'd1;

    always @(posedge clk) if (f_past && rst_n && $past(rst_n)) begin
        // a memory write only follows a completed byte of a WRITE frame, while memory is free
        if (mem_req && mem_we)
            assert ($past(byte_done) && $past(cmd) == CMD_WRITE && $past(mem_ok));
        // memory reads only while memory is free
        if (mem_req) assert ($past(mem_ok));
        // debug strobes only from a completed byte
        if (dbg_run_we || dbg_step != 4'd0 || dbg_pc_we != 4'd0 || (dbg_rf_req && dbg_rf_we))
            assert ($past(byte_done) && $past(cmd) == CMD_WRITE);
        // CS_n high for 3 clocks (at the pin) puts the port back to idle
        if (f_cs_high == 2'd3) assert (bit_cnt == 3'd0 && byte_idx == 3'd0 && tx == 8'd0);
        // while idle, MISO is low
        if (!active) assert (!miso || $past(active));
    end
`endif
endmodule
