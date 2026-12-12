# Routing-congestion investigation (gds #4 timeout): results so far (WIP, 2026-12-12)

CI gds #4 (bc69a42) GRT: Metal2 83.09% (ov 1187), Metal3 90.20% (ov 6835), Metal4 36.95% (ov 188),
total 72.28% / ov 8210, WL 3,783,708 um; DRT 58,509 -> 36,899 -> stuck ~6.5-8k violations.
DRT iteration 0 wire: M2 896k um, M3 1,310k um, M4 442k um. Iteration 0 shorts: M2 19,974,
M3 8,130, M4 8,658; Metal2 spacing 8,961.

Key reading: Metal3 is the ONLY horizontal signal layer (M1 is not routed, TopMetal1 is the TT
power layer, RT_MAX_LAYER is forced to Metal4 by tt-support-tools), while vertical demand has M2
and M4. Utilization (66%) is above the 60% target, so GPL already spreads cells uniformly:
lowering PL_TARGET_DENSITY or adding cell padding cannot spread them further (padding raises
the effective utilization). The fix has to cut wire/cell count (or horizontal wire).

## Local flow (scripts/route-estimate.sh, 2022 OpenROAD in tools/eda), gds #4 netlist/config

| stage | movable um^2 | util rows | note |
|---|---|---|---|
| GPL (routability-driven) | 546,187 | 60.0% | |
| repair_design | 612,360 | 67.2% | |
| CTS | 618,727 | 67.9% | |
| post-CTS repair | 633,875 | 69.6% | hold 13k/820; slow setup -0.24 ns, typ +5.89 |
| GRT | (stopped by owner before the report) | | calibration still to do |

## Synthesis-only std-cell area (LibreLane synthesize.py, AREA 2)

| variant | synth um^2 | vs a2 |
|---|---|---|
| a2 (gds #4) | 541,318 | - |
| a2 fifo2 | 500,343 | -41k |
| a2 ports3 | 477,734 | -64k |
| a2 latch (register file in dlhq_1 latches + 60 lgcp_1 clock gates) | 454,281 | -87k |
| a2 latch + fifo2 | 410,526 | -131k |
| a2 latch + fifo2 + ports3 | 355,259 | -186k |
| a2 rfsram (2 x 2P_64x32 macros, +2 x 703x75 um macro area) | 340,514 | -201k |

The latch register file saves about as much standard-cell area as the 2P SRAM version, with no
macro (no PSM-0069 risk, no 703 um-wide routing wall, no 5.1 ns SRAM read in the critical path).
