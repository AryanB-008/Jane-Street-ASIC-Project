// mt_sram (FPGA build): drop-in replacement for src/mt_sram.v as inferred block RAM.
// Same module name and ports, so src/mt_top.v is used unchanged; the FPGA build reads this
// file instead of src/mt_sram.v (and does not read the IHP macro models).
//
// Behaviour, identical to the chip's SRAM macro wrapper:
// - Synchronous: a read issued in cycle n (en=1, we=0) shows rdata from cycle n+1 on;
//   rdata then holds until the next read.
// - Byte write mask; a write does not change rdata ("no change" write mode in Xilinx terms).
// - AW = 10 -> 1024x32 (4 KB, one RAMB36), AW = 11 -> 2048x32 (8 KB, two RAMB36).
// Contents are not initialised (the loader writes everything a program uses); on the FPGA
// they start at 0, in simulation at X, as on the chip.
// Checked against the IHP macro model cycle by cycle (fpga/sim/test_sram_eq.py) and with the
// chip's own SRAM tests (test/test_sram.py), both run by `make -C fpga/sim`.
`default_nettype none
module mt_sram #(
    parameter AW = 10
) (
    input  wire          clk,
    input  wire          en,
    input  wire          we,
    input  wire [3:0]    wmask,
    input  wire [AW-1:0] addr,
    input  wire [31:0]   wdata,
    output wire [31:0]   rdata
);
    (* ram_style = "block" *) reg [31:0] mem [0:(1 << AW) - 1];
    reg [31:0] q;
    integer i;

    always @(posedge clk) begin
        if (en) begin
            if (we) begin
                for (i = 0; i < 4; i = i + 1)
                    if (wmask[i])
                        mem[addr][8 * i +: 8] <= wdata[8 * i +: 8];
            end else begin
                q <= mem[addr];
            end
        end
    end
    assign rdata = q;
endmodule
