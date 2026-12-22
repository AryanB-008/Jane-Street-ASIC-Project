# Place-and-route timing constraints (owner, 2026-12-22).
# Everything from LibreLane's default SDC, plus extra HOLD margin only on the two SRAM macros.
# Why: CI run 50739425445 failed hold by 19 ps on spi_wdata -> DMEM A_DIN; a chip-wide margin of
# 0.08/0.1 added ~2,000 extra delay cells everywhere and broke routing/timing. Raising the hold
# uncertainty on the SRAM clock pins makes the hold repair pad only the SRAM input paths.
# Signoff timing also sees this extra hold uncertainty on the SRAM clock pins (stricter there).
source $::env(SCRIPTS_DIR)/base.sdc
set_clock_uncertainty -hold [expr {$::env(CLOCK_UNCERTAINTY_CONSTRAINT) + 0.20}] \
    [get_pins {u_top.u_dmem.g_1k.u_mem/A_CLK u_top.u_imem.g_1k.u_mem/A_CLK}]
