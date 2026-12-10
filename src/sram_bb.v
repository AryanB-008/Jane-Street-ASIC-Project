/*
 * SPDX-License-Identifier: Apache-2.0
 * Black-box declarations of the IHP SRAM macros, for synthesis and linting (pattern from
 * TinyTapeout/ttihp-cmos5l-sram-example). The layouts come from the PDK (MACROS in
 * src/config.json). Simulation uses IHP's behavioural models in test/sram_model instead, so
 * this file is skipped when SIM is defined.
 */
`default_nettype none
`ifndef SIM
/* verilator lint_off DECLFILENAME */
/* verilator lint_off UNUSEDSIGNAL */
/* verilator lint_off UNDRIVEN */
// Blackbox declarations of the SRAM macros for local Yosys runs (scripts/synth-area.sh).
// Not used by the Tiny Tapeout flow, which gets the macros from src/config.json, and not in
// info.yaml for that reason.
(* blackbox *)
module RM_IHPSG13_1P_1024x32_c2_bm_bist (
    input A_CLK, input A_MEN, input A_WEN, input A_REN, input [9:0] A_ADDR, input [31:0] A_DIN,
    input A_DLY, output [31:0] A_DOUT, input [31:0] A_BM, input A_BIST_CLK, input A_BIST_EN,
    input A_BIST_MEN, input A_BIST_WEN, input A_BIST_REN, input [9:0] A_BIST_ADDR,
    input [31:0] A_BIST_DIN, input [31:0] A_BIST_BM);
endmodule
(* blackbox *)
module RM_IHPSG13_1P_2048x32_c2_bm_bist (
    input A_CLK, input A_MEN, input A_WEN, input A_REN, input [10:0] A_ADDR, input [31:0] A_DIN,
    input A_DLY, output [31:0] A_DOUT, input [31:0] A_BM, input A_BIST_CLK, input A_BIST_EN,
    input A_BIST_MEN, input A_BIST_WEN, input A_BIST_REN, input [10:0] A_BIST_ADDR,
    input [31:0] A_BIST_DIN, input [31:0] A_BIST_BM);
endmodule
(* blackbox *)
module RM_IHPSG13_2P_64x32_c2 (
    input A_CLK, input A_MEN, input A_WEN, input A_REN, input [5:0] A_ADDR, input [31:0] A_DIN,
    input A_DLY, output [31:0] A_DOUT, input B_CLK, input B_MEN, input B_WEN, input B_REN,
    input [5:0] B_ADDR, input [31:0] B_DIN, input B_DLY, output [31:0] B_DOUT);
endmodule
`endif
