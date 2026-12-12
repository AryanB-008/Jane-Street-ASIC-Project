# Plan 3 — Stretch features within the area budget, bring-up, write-up, submission

**Status:** approved by the owner (2026-12-11, session 5). **Deadline:** 2027-01-18 23:59 AoE (submit by Jan 17).

**Budget:** after the area fix the chip is ~66% utilized (CI scale); placement needs <= ~70%.
That leaves roughly 30k um^2 of post-flow area for new hardware. Every RTL change is defined in
the ISS first, then RTL, then re-measured with `scripts/place-estimate.sh` (must stay <= 70%,
hold met, setup met at typ) before it is merged. Stretch features are ordered by value per area.

**Rules:** as in Plans 1-2 and CLAUDE.md (C only, no AI attribution in commits, every GitHub
action only with the owner's explicit permission, spare capacity only for necessary work).

## Tasks

### Task 1: Cheap port upgrades found by the driver work (tiny area)
- WAIT "start on event" (WAIT[2]): when the watcher fires at cycle E, the hardware arms
  START_AT = E + PERIOD. UART RX then needs no software timing (today: P >= ~256 in-thread).
- STATUS[10] "WAIT armed, not fired" (non-blocking check for getc_timeout).
- GPIO_OUT/GPIO_OE set and clear aliases (write-1-to-set / write-1-to-clear) so threads can share
  GPIO without read-modify-write races.
- OUT_AT at the counter-wrap edge (T = NOW - (2^31-1)) acts next cycle like any late time.
- Update UART driver (+ tests) to use start-on-event; ISS, GPU model, formal properties, lockstep.

### Task 2: Edge-capture "sniffer" mode (small area)
- A port mode that pushes (timestamp, pin level) into the RX FIFO on every edge of its in pin.
- Demo: the chip records its own UART/I2C traffic on another thread and the test compares the
  captured edges with sigrok's decode. Novelty for the write-up: the chip debugs its own bus.
- DONE 2026-12-11: CFG[30] SNIFF (rules in model/metronome/ports.py docstring and Plan 2's
  pinned decisions); C API mt_port_sniff_start/read/stop, mt_sniff_time/level,
  mt_port_rx_count; demo sw/examples/sniff.c; tests model/tests/test_sniff.py (ISS + C demo),
  GPU cross-check lanes + coverage features, RTL lockstep programs (test_core_ports.py
  sniff_*), random generator (rgen_ports: 15% of configurations sniff), formal (port.sby:
  push == edge, word == {level, NOW}, FIFO count, overflow rises/falls only as specified),
  full chip test/test_sniff.py (pad waveform + sigrok on both + C decode + device model).

### Task 3: Target (device) roles (small-medium area)
- External clock for a port (shift on edges of a chosen input pin) for SPI target and I2C target.
- Demos: SPI target and I2C target in C, checked against the controller models + sigrok.

### Task 4: USB 1.1 low-speed device — only if Tasks 1-3 leave budget
- NRZI + bit stuffing + SE0/differential pair in the port, edge-aligned receive (DPLL), CRC5/16
  via the existing CRC unit; C enumeration demo against a USB host model. Skip if the estimate
  exceeds 70%.

### Task 5: Gate-level and physical sign-off
- After a green CI gds: run the full-chip suites on the CI gate-level netlist locally (IHP cell
  + SRAM models), check precheck, IR drop and SRAM power reports, multi-corner STA.

### Task 6: FPGA bring-up (owner's laptop, Vivado)
- Owner verifies `fpga/boolean.xdc` pins against the Boolean Board manual, builds with
  `fpga/build.tcl`, loads demos with `python -m mtload --backend fpga-uart`; capture waveforms
  (ILA or a logic analyzer) for the write-up.

### Task 7: Write-up, datasheet, demo video
- Finish `docs/writeup/WRITEUP.md` (draft in progress) with final numbers; `docs/info.md`;
  a demo video script; reproducibility instructions.

### Task 8: Freeze and submit
- Feature freeze by Jan 12, final CI green (gds, precheck, gl_test), tag, submission form.

## Order and parallelism
Tasks 1, 2, 7 in parallel now; Task 3 after Task 1 (shared port code); Task 4 only if budget;
Task 5 as soon as a CI build is green; Task 6 whenever the owner has time.
