# Separate IR-drop analysis (OpenROAD PSM)

The LibreLane IR-drop step is off in `src/config.json` (`RUN_IRDROP_REPORT false`, owner decision
2026-12-16): PSM's connectivity check stops with PSM-0069 because our VPWR stripes cross a Metal4
obstruction band in the SRAM LEF that has no metal in the SRAM GDS. This directory analyses IR
drop on the final layout outside the flow.

## One command

```bash
scripts/detach.sh irdrop verif/irdrop/run.sh runs/wokwi      # any finished LibreLane run dir
# -> verif/irdrop/results/summary.md, irmap_*.png, one folder per scenario (psm.log, power.rpt,
#    voltage-VPWR.csv / voltage-VGND.csv = voltage at every instance terminal)
```
About 1 min per scenario, `JOBS` (default 8) in parallel, ~0.8 GB each. Subsets:
`CORNERS="typ" ACTS="default" SOURCES="EDGE2" verif/irdrop/run.sh <run>`.

## What it does

1. `lef_band.py` (KLayout): reads the SRAM LEF's Metal4 OBS, picks the 32 short "band"
   rectangles (macro y 39.085-45.205) and measures the SRAM GDS Metal4 (50/0 drawing + 50/2 pin)
   inside each: **0 um2 in all 32** (1570 um2 of obstruction with no metal under it). It writes a
   patched LEF in which each band rectangle is replaced by the GDS Metal4 inside it, i.e. simply
   removed. The 73 full-height OBS columns and all pins are unchanged. A copy is kept as
   `RM_IHPSG13_1P_1024x32_c2_bm_bist.noband.lef` (= the PDK LEF minus exactly those 32 lines).
2. `irdrop.tcl` (OpenROAD): builds a fresh database from the tech/std-cell LEFs, the patched SRAM
   LEF and the final DEF; reads the corner's liberty files, the SDC and the routed SPEF; runs
   `report_power`; then `check_power_grid` + `analyze_power_grid` for VPWR and VGND.
3. A control run with the stock LEF reproduces the flow's failure (PSM-0069, "Shorts" with the
   band, VGND fine).
4. `summarize.py`: table, SRAM supply-pin voltages, IR maps.

## Scenarios

- Corners: typ 1.20 V/25 C, fast 1.32 V/-40 C (highest current), slow 1.08 V/125 C (the
  timing-critical corner; the same mV is a larger share of a lower VDD). One routed SPEF (nom).
- Activity (60 MHz clock from the SDC):
  - `default`: OpenSTA's default (primary inputs toggle in 10% of cycles, activity propagated
    through the logic; flops/clock tree at their real rate); SRAM power from its liberty `when`
    conditions.
  - `stress`: every net toggles in 20% of cycles AND both SRAMs draw their highest per-access
    energy every cycle (A_CLK "A_MEN & A_WEN & A_REN": 61.9 / 76.3 / 49.3 pJ typ/fast/slow =
    3.71 / 4.58 / 2.96 mW each at 60 MHz). The CPU never writes and reads both memories every
    cycle, so this is an upper bound.
- Where the supply enters the tile (the Tiny Tapeout chip-level grid is on TopMetal1 above the
  tile and the tile's power goes through TT's power switch; neither is in the local files, so
  several models bracket it):
  - `EDGE2`: a source at both ends (top and bottom tile edge) of every Metal4 stripe;
  - `EDGE_T` / `EDGE_B`: only one end (worst case: power from one tile edge only);
  - `STRAPS` / `FULL`: PSM's own models, the whole Metal4 grid nearly ideal (optimistic).
  The TT power switch's own resistance is not included (not available locally).
- Guidance used: VPWR drop + VGND bounce < 5% of VDD in total (common static IR sign-off rule).

## Using the patched LEF in the real flow

`variant.sh` builds the full chip from `src/config_merged.json` with only two changes (patched SRAM
LEF, `RUN_IRDROP_REPORT true`). See the results and the recommendation in `docs/STATUS.md`.
