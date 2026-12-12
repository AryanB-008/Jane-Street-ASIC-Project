#!/usr/bin/env python3
"""Area experiments for scripts/place-estimate.sh: copy src/ and apply RTL variants to the COPY.
Not functionally verified: for sizing only.
  make_variant.py <src_dir> <dest_dir> [fifo2] [ports3] [rfsram] [latch] [areset]
fifo2  : timed-port TX/RX FIFOs 2 deep instead of 4 (mt_port.v)
ports3 : 3 timed ports instead of 4 (mt_ports.v; port 3 outputs tied off)
latch  : register file in latches + clock gates (mt_regfile USE_LATCH=1)
rfsram : register file in two RM_IHPSG13_2P_64x32_c2 macros (mt_regfile USE_SRAM=1)
areset : every 'always @(posedge clk) begin if (!rst_n)' block gets an asynchronous reset,
         so flops use the dfrbpq RESET_B pin instead of a tie cell + reset gating
"""
import re, shutil, sys

src, dst, variants = sys.argv[1], sys.argv[2], sys.argv[3:]
shutil.copytree(src, dst, dirs_exist_ok=True)


def edit(name, pairs, regex=False):
    p = f"{dst}/{name}"
    t = open(p).read()
    for a, b in pairs:
        if regex:
            t2, n = re.subn(a, b, t)
        else:
            n = t.count(a)
            t2 = t.replace(a, b)
        assert n > 0, (name, a)
        t = t2
    open(p, "w").write(t)


for v in variants:
    if v == "fifo2":
        edit("mt_port.v", [
            ("reg [31:0] txq [0:3];", "reg [31:0] txq [0:1];"),
            ("reg [31:0] rxq [0:3];", "reg [31:0] rxq [0:1];"),
            ("reg [1:0]  tx_rd, tx_wr, rx_rd, rx_wr;", "reg        tx_rd, tx_wr, rx_rd, rx_wr;"),
            ("tx_cnt == 3'd4", "tx_cnt == 3'd2"),
            ("!= 3'd4", "!= 3'd2"),
            ("tx_rd <= 2'd0; tx_wr <= 2'd0;", "tx_rd <= 1'b0; tx_wr <= 1'b0;"),
            ("rx_rd <= 2'd0; rx_wr <= 2'd0;", "rx_rd <= 1'b0; rx_wr <= 1'b0;"),
            ("tx_wr + 2'd1", "tx_wr + 1'b1"), ("rx_rd + 2'd1", "rx_rd + 1'b1"),
            ("rx_wr + 2'd1", "rx_wr + 1'b1"), ("tx_rd + 2'd1", "tx_rd + 1'b1"),
        ])
    elif v == "ports3":
        edit("mt_ports.v", [
            ("for (g = 0; g < 4; g = g + 1) begin : g_port",
             "assign rd[3] = 32'd0; assign rdy[3] = 1'b1; assign data_out[3] = 1'b0;\n"
             "        assign clk_out[3] = 1'b0; assign cfg[127:96] = 32'd0;\n"
             "        for (g = 0; g < 3; g = g + 1) begin : g_port"),
        ])
    elif v == "rfsram":
        edit("mt_regfile.v", [("parameter USE_SRAM = 0", "parameter USE_SRAM = 1")])
    elif v == "nosoe":   # cost of WAIT start-on-event (Plan 3 T1): never armed, so no adder
        edit("mt_port.v", [("wire        soe_n       = wait_w ? wdata[2] : (~start_w & wait_soe);",
                            "wire        soe_n       = 1'b0;")])
    elif v == "latch":
        edit("mt_regfile.v", [("`define MT_RF_LATCH_DEFAULT 0", "`define MT_RF_LATCH_DEFAULT 1")])
    elif v == "areset":
        for f in ("mt_periph.v", "mt_crc.v", "mt_port.v", "mt_mmio.v", "mt_spi_dbg.v",
                  "mt_core.v", "mt_top.v"):
            edit(f, [(r"always @\(posedge clk\) begin(\s*)if \(!rst_n\)",
                      r"always @(posedge clk or negedge rst_n) begin\1if (!rst_n)")], regex=True)
    else:
        sys.exit(f"unknown variant {v}")
