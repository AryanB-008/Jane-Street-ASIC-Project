/*
 * Copyright (c) 2026 Metronome authors
 * SPDX-License-Identifier: Apache-2.0
 *
 * Tiny Tapeout wrapper. Team-neutral top module name chosen by the owner (only the tt_um_
 * prefix is required; it must be unique on the shuttle). Also in info.yaml and test/tb.v.
 */

`default_nettype none

module tt_um_metronome_protocol_emu (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // IOs: Input path
    output wire [7:0] uio_out,  // IOs: Output path
    output wire [7:0] uio_oe,   // IOs: Enable path (active high: 0=input, 1=output)
    input  wire       ena,      // always 1 when the design is powered, so you can ignore it
    input  wire       clk,      // clock
    input  wire       rst_n     // reset_n - low to reset
);

  mt_top #(.IAW(10), .DAW(10)) u_top (
      .clk(clk), .rst_n(rst_n), .ui_in(ui_in), .uo_out(uo_out),
      .uio_in(uio_in), .uio_out(uio_out), .uio_oe(uio_oe)
  );

  // List all unused inputs to prevent warnings
  wire _unused = &{ena, 1'b0};

endmodule
