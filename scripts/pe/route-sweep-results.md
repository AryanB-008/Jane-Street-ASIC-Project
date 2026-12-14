# Routing-congestion investigation (gds #4 timeout): results so far (WIP, 2026-12-12)

## The CI failure
CI gds #4 (bc69a42) GRT: Metal2 83.09% (ov 1187), Metal3 90.20% (ov 6835), Metal4 36.95% (ov 188),
total 72.28% / ov 8210, WL 3,783,708 um. Detailed routing: 58,509 -> 36,899 -> ... stuck ~6.5-8k.
**The violations that never clear are on Metal4** (final iteration: M4 short 5,434 + spacing 725;
M2 72, M3 283). Iteration 0: M2 short 19,974, M3 8,130, M4 8,658; iteration 3: M4 short 8,790.
So M2/M3 congestion clears; Metal4 does not, although GRT put M4 at only 37%. Unexplained yet:
suspects are the SRAM areas (1P macro LEF: M1/M3 fully blocked, M4 only partly blocked, power
columns at 5.62 um pitch, plus the full-height Project.ExtendPowerStripes stripes over them) and
detours forced onto M4 by the full M3. A local detailed-routing run (runs/psm/drt.tcl on the base
placement + ExtendPowerStripes stripes, scripts/pe/drc_summary.py to bin the violations) was 40%
through iteration 0 (17,616 violations) when stopped.

Metal3 is the ONLY horizontal signal layer (M1 not routed, TopMetal1 = TT power, RT_MAX_LAYER forced
to Metal4 by tt-support-tools).

## Local estimator calibration (scripts/route-estimate.sh, 2022 OpenROAD)
Same netlist/config as gds #4: local GRT M2 77.3%, M3 92.0% (ov 6,228), M4 33.3%, WL 3.97M um vs CI
83.1 / 90.2 (ov 6,835) / 37.0, WL 3.78M. Usage % within ~2-6 points. GRT run-to-run noise between
similar variants is about +-4 points of M3 (placement differences).

## Where the demand is (scripts/pe/hotspots.py, base)
Metal3 demand by signal: register file storage + read muxes (u_rf rf) 23.5%, port FIFOs txq 7.3% +
rxq 4.8%, periph p_cfg 5.4%, port event/start times, CRC, shifters ~2-3% each. By module: ports
38%, register file 29%. Hot area: the region above the SRAMs (x 0-850, y 340-711) and x 850-1250.

## Sweep (local GRT; d = PL_TARGET_DENSITY_PCT; all AREA 2, unc 0.15, hold 0.05, routability GPL)
| variant | synth um^2 | M2 % | M3 % / overflow | M4 % | WL um | note |
|---|---|---|---|---|---|---|
| base (gds #4) | 541,318 | 77.3 | 92.0 / 6,228 | 33.3 | 3.97M | CI: 90.2 / 6,835 |
| base, no routability GPL | 541,318 | 64.6 | 83.2 / 9,274 | 18.3 | 3.29M | |
| base, macros bottom-right | 541,318 | 74.8 | 95.2 / 12,285 | 23.4 | 3.80M | worse |
| fifo2 | 500,343 | 83.1 | 95.4 / 10,109 | 46.2 | 4.39M | worse (util just under 60%) |
| ports3 | 477,734 | 56.0 | 75.8 / 4,406 | 11.0 | 2.79M | drops a port (feature) |
| rfsram (2 x 2P_64x32) | 340,514 | 62.2 | 80.4 / 2,692 | 26.6 | 2.86M | PSM risk, 5.1 ns read |
| latch d60 | 454,281 | 74.1 | 88.4 / 4,926 | 37.0 | 3.81M | |
| latch d50 / d40 | 454,281 | 70.2 | 86.6 / 4,897 ; 86.5 / 4,939 | 28 | 3.55M | |
| cg8 d40 (clock gating only) | 494,140 | 69.2 | 84.6 / 3,375 | 26.5 | 3.43M | config only |
| latch + cg8 d40 | 434,383 | 64.4 | 81.4 / 3,326 | 22.9 | 3.21M | |
| latch + cg8 d40, macros right | 434,383 | 64.4 | 81.7 / 1,809 | 23.0 | 3.21M | |
| **latch + cg8 d60** | 434,383 | 60.8 | **77.5 / 1,455** | 28.7 | 3.13M | best keeping all features |
| latch + cg8 d70 | 434,383 | 62.9 | 80.1 / 1,841 | 37.5 | 3.33M | |
| latch + fifo2 d60 | 410,526 | 59.8 | 75.4 / 2,261 | 28.1 | 3.10M | FIFO depth 2 |
| latch + fifo2 d40 | 410,526 | 66.0 | 82.1 / 5,557 | 26.2 | 3.36M | spreading hurts |
| latch + fifo2 + cg8 d60 | 397,099 | 57.4 | 74.3 / 1,668 | 25.2 | 2.92M | |
| latch + fifo2 + cg8 d40 | 397,099 | 61.8 | 78.5 / 3,504 | 20.6 | 3.07M | |
| latch + fifo2 + ports3 d60 | 355,259 | 51.9 | 67.3 / 1,325 | 22.8 | 2.63M | drops a port |

latch = mt_regfile USE_LATCH (define MT_RF_LATCH); cg8 = SYNTH_CLOCKGATE_MIN_WIDTH 8 with
SYNTH_CLOCKGATE_POSEDGE_ICG sg13cmos5l_lgcp_1/GATE/CLK/GCLK (LibreLane automatic clock gating:
enable flops lose their hold muxes). Lower density only helps while utilization is above it;
spreading a design that fits under 60% lengthens wires and raises M3 usage.

On current main (Plan 3 T1 port upgrades): synth base 553,337 (+12k), latch+cg8 442,116,
latch+cg4 443,135; their route runs were stopped before GRT.

## 2P SRAM register file / PSM-0069
odb_stripes.py paired VPWR/VGND stripes only within 6.5 um (the 1P macros' 5.62 um column pitch);
the 2P_64x32 arrays have 8.84 um, so every 2P array stripe stayed unpaired ("array L: 0 pairs,
array R: 0 pairs", VPWR 34 / VGND 30). Fixed (commit 989e426): the pitch is measured per macro
region; the 2P macros now get 11 / 2 / 10 pairs, 23 / 23 stripes; 1P results unchanged. Whether
this was PSM-0069's cause is not proven (no gds #1 log; the local 2022 OpenROAD cannot run the
whole step or the IR-drop check on a routed design).

## Update 2026-12-13 (current main: Plan 3 T1 port upgrades; src unchanged since 7769e4f)
| variant (main) | synth um^2 | local GRT |
|---|---|---|
| m_base (= config on main) | 553,337 | M2 72.4%, M3 90.5% / ov 12,494, M4 23.1%, WL 3.68M |
| m_latch (latch regfile only) | 465,362 | (stopped before GRT) |
| m_latch_cg8 | 442,116 | (stopped) |
| m_latch_cg4 | 443,135 | (stopped) |
| m_latch_cg8_nosoe (no WAIT start-on-event) | 436,151 | (stopped); start-on-event costs ~6k um^2 synth |
m_latch_cg8 netlist: 1,920 dlhq_1 latches, 112 lgcp_1 clock gates (60 register file + 52 automatic),
3,210 flops (base: 5,226 flops).

sg13cmos5l_lgcp_1 (on the PDK synth/PnR exclude lists): no defect documented in the PDK release
notes; the liberty marks it clock_gating_integrated_cell "latch_posedge" with setup/hold on GATE;
the CDL is a standard CLK-low latch + NAND + inverter ICG; LEF/GDS ship. The exclude list mirrors
the upstream sg13g2 defaults (with sighold, slgcp, sdfbbp (obsolete per release notes), dfrbp_2),
which keep special cells away from ABC mapping and resizer swaps; hand instantiation and Yosys'
clockgate pass are the normal ways to use an ICG. Verdict: usable; the residual risk (layout never
exercised in a TT IHP tapeout we know of) is checked by the CI precheck's DRC/LVS.

Metal4 investigation: local detailed routing (runs/psm/drt.tcl) is too slow under load to finish
iteration 0 (two attempts stopped at 10-40%); no binning result yet.

## Update 2026-12-13 afternoon: what the stuck Metal4 violations are
Local detailed routing (runs/psm/drt.tcl, 10 threads, gds #4 placement + the PDN incl. the
ExtendPowerStripes stripes; scripts/pe/drc_summary.py) after iteration 1: 43,749 violations,
Metal4 15,013 of which 12,417 lie INSIDE the two SRAM footprints (x 200-850, y 0-340),
shorting with VPWR/VGND stripes and the macro's own Metal4. They are wrong-way (horizontal)
Metal4 segments, e.g. u_top.u_spi.cs_s[1] at y = 272.9 um running 22 um across IMEM.
A Metal4 routing obstruction over the macros does NOT remove them (iteration 2: 15,251 inside
the macros, now also shorting with the obstruction): the router is forced there by the global
route. The SRAM area has no horizontal routing layer at all (the macro blocks Metal1 and Metal3
completely), so any global route that crosses an SRAM horizontally is unroutable; GRT only
does that when Metal3 around it overflows (-allow_congestion keeps the overflow). So the stuck
Metal4 shorts are a symptom of the Metal3 overflow, and the cure is GRT overflow ~0 (the
obstruction is harmless but not the fix).

## Update 2026-12-14: Metal1 routing (RT_MIN_LAYER Metal1) is the fix
Global routing with signals on Metal1-Metal4 (clocks Metal2-4), Metal4 obstruction over the SRAMs:
| design (current main unless noted) | M1 % | M2 % | M3 % | M4 % | overflow | WL |
|---|---|---|---|---|---|---|
| base (today's config) | 61.5 | 50.5 | 56.3 | 13.9 | 0 | 3.08M |
| latch register file | 54.0 | 45.8 | 54.2 | 13.9 | 0 | 2.84M |
| latch + clock gating | 51.8 | 45.5 | 56.6 | 13.5 | 0 | 2.82M |
(without Metal1: base 90.5% M3 / overflow 12,494.)

Detailed routing (2022 OpenROAD, more pessimistic than CI's: iteration 0 104k locally vs 58.5k
in CI for gds #4), violations after each iteration, Metal1-4 + Metal4 obstruction:
- gds #4 netlist/placement (base): 168,399 / 24,577 / 21,699 / 6,237 / 3,318 / 2,138 / 1,363 /
  1,088 / 989 / 884 / 696 / 615 / 548 (13 iterations, still falling; LibreLane runs up to 64).
- latch + clock gating at density 60 (cells clustered, main): 149,737 / 31,708 / 29,185 /
  15,024 / 10,743 / 8,522 / 6,937 / 6,197 / 5,600 / 5,338 / 3,998 (11 iterations).
- Metal2-4 only, for comparison: base 104,207 / 43,749 / 34,694 (with obstruction);
  latch + clock gating 123,662 / 55,756 / 42,063. CI (gds #4) stalled at ~6,500 after 50.
Base + Metal1 converges best, so the recommendation needs no RTL change: RT_MIN_LAYER Metal1,
RT_CLOCK_MIN_LAYER Metal2, ROUTING_OBSTRUCTIONS (Metal4 over the SRAMs). The latch register file
and automatic clock gating stay available (mt_regfile USE_LATCH via MT_RF_LATCH; the CLOCKGATE knob)
as area options (-110k um^2), not needed for routing.
Being checked (runs/drt_chain.sh, detached): the same detailed routing on CURRENT main's base
placement (runs/psm/drt_mbase_m1) and on latch + clock gating at uniform density.

## Update 2026-12-14/15: CI-exact exploration (explore-routing branch, OpenROAD 26.4)
The 2022-OpenROAD estimates above were wrong about Metal1 (CI: only 17.7k Metal1 resources vs
200k Metal3) and about the obstruction. All numbers below are from GitHub runners running the TT
flow (tt_tool --harden, LibreLane 3.1.0rc1 container), one variant per job
(.github/workflows/explore.yml on branch explore-routing, scripts/pe/explore/).

Why routing never converged with the SRAMs at the left (x 3.36 / 430.48): global routing sends
nets THROUGH the DMEM footprint (it has standard cells to its right, at low y, and above it),
on layers the macro blocks completely (Metal1/2/3; local GRT: 58-122 nets, 1,300-2,400 guide
boxes inside DMEM). Detailed routing can only use the gaps between the macro's Metal4 supply
columns there, so these nets end as Metal4 shorts with the columns/stripes that never clear.
The ROUTING_OBSTRUCTIONS Metal4 box does not change global-routing capacity at all (identical
resources with/without it: GRT already counts nothing over the macro) and only adds shorts.
GRT_ADJUSTMENT (global) had no effect in OpenROAD 26.4 (identical results at 0.15 and 0.3).

Round 1 (12 variants, commit ef1035b; "drt" = violations per iteration; 325-min budget):
| variant | std util | GRT overflow (M3 %) | DRT result |
|---|---|---|---|
| c_m1_obs (= main, gds #5) | 72.5% | 12,165 (92.6) | stuck, ~10k M4 shorts over DMEM |
| m1 (no obstruction) | 72.5% | 12,165 (92.6) | stuck, 9.4k M4 shorts over DMEM |
| m2 (no M1, no obs; = gds #4) | 72.5% | 19,202 (99.1) | stuck, M4 shorts over DMEM+IMEM |
| m1_vhalo20 (macro halo 20) | 72.5% | 11,195 (91.5) | stuck |
| m1_latch | 59.8% | 3,216 (82.0) | stalled ~2,400 (53 iters, 309 min), all M4 over DMEM |
| m1_latch_cg (+ clock gating) | 56.9% | 5,298 (82.7) | stuck (4.1k M4 over DMEM) |
| m2_latch / m2_latch_cg | 59.9 / 56.9% | 12,052 / 11,519 | stuck / DRT-0218 crash |
| m1_split (IMEM left, DMEM right) | 72.4% | 4,553 (90.0) | stalled ~1,800, M4 over DMEM |
| m1_latch_split | 59.7% | 2,415 (82.0) | stalled ~1,000 |
| **m1_right** (both SRAMs at the right end) | 72.4% | **666 (79.3)** | **0 after 12 iterations** (185 min total) |
| **m1_latch_right** | 60.2% | **149 (68.2)** | **0 after 6 iterations** (91 min total) |
Both right-side runs then stopped in OpenROAD.IRDropReport (PSM-0069): the SRAM LEF has a Metal4
OBS band (macro y 39.085-45.205) across every supply column; the extended stripes cross it, so
PSM sees VPWR "shorts" to the macro (32 on a placed right-side design, nothing unconnected). The
macro GDS has no Metal4 in that band (KLayout check), so the IR-drop report is switched off
(RUN_IRDROP_REPORT false); the precheck's DRC/LVS checks the real layout. Positions with odd or
even n give the same PSM result. Original left placement has the same 32 + obstruction shorts.

### State at handoff (2026-12-15 ~01:50 IST, WIP)
- Local OpenROAD 26.4, round-3 placement (SRAMs right, x 868.84/1295.96, flop RF): GRT at the
  effective 30% derate: overflow 3,494, 27 nets inside the SRAMs (CI round-1 m1_right had 666 and
  converged: placement luck). Same odb with GRT_LAYER_ADJUSTMENTS 0.15: overflow 0, M3 66.5%,
  0 nets inside the SRAMs (runs/loc/o15). Its detailed routing (64 iterations) runs as drt_o15.
- Pending CI (branch explore-routing): round 2 ac536e0 (even x 857.6/1284.72: has a cell strip
  right of DMEM -> superseded), ext-clock 0fa89a1, round 3 68b6ab6 (odd positions, density 56/66,
  latch, ext-clock, Metal2), round 4 7bb6a36 (adjustment 0.15 on flop/latch/ext-clock/Metal2 and
  on the ORIGINAL left floorplan). Each push also runs the official gds+precheck+gl_test on the
  branch config (round 4 = SRAMs right + adjustment 0.15 + no obstruction + no IR-drop report).
- Read results: scripts/pe/explore/poll.sh <sha> (public API, 60 req/h) or runs/watch*.log.
