# Status and handoff log

Newest entries at the top. Each session: add what was done, decisions made, and the exact next
step, so a fresh session (possibly on another account) can continue.

## ▶ CURRENT STATE — READ THIS FIRST (updated 2026-12-22 21:30; keep this block current)

**For a new session / account:** read `CLAUDE.md` (rules: GitHub permission per action, no AI
attribution, C only, no installs, no feature cuts without asking, long runs via
`scripts/detach.sh`), then this block, then `runs/INDEX.txt` (main + every
`.claude/worktrees/*/runs/INDEX.txt`) for jobs that finished or died. Owner's local tools
(untracked): `scripts/safe-to-restart.sh`, `./view-layout.sh` (KLayout), `./view-magic.sh` (Magic).

**The chip is finished.** Design = `rfpipe`, merged in main `84ff22e`, where every official CI job
passed (gds run 51014992574, 2 h 31 min; precheck, gl_test, viewer, test, docs). `src/`, `info.yaml`
and the workflows have not changed since. Final layout: `.claude/worktrees/rfpipe/runs/wokwi/final`
(setup +0.73 ns slow, hold +0.04 ns, DRC/LVS/antenna clean, gate-level 11/11, EQY 1,034/1,034,
riscv-formal 44/44). Backup design: `fastmem` (explore-routing 970ad02), also green.

**Added after the freeze, in C only (2026-12-22):** low-speed USB keyboard, CAN 2.0A/B node (up to
500 kbit/s), 10BASE-T Ethernet send and receive (receive: short, clean link, +-5 ns edge jitter).
- Merged version: `scripts/run-tests.sh` 82/82 groups pass (Icarus); all 59 bench suites also on Verilator.
- Final layout's gates and the 60 MHz FPGA netlist: USB 3/3 on each, Ethernet 2/2 on each (one short
  frame sent, one received), CAN 2/2 on each (frame types
  at 500 kbit/s, arbitration).
- Limits are in README "What it cannot do" and write-up 4.6. Nothing has run on real hardware.

**Next steps**
1. After a push to main: read its CI (scripts/ci-watch.sh, about 2.5 h), then tag v1.0 on the green
   commit (needs the owner's permission).
2. Owner: sign-up form, review of write-up section 9 (AI use), submission by 2027-01-17/18
   (`docs/SUBMISSION_CHECKLIST.md`); optional: board tests with `fpga/HARDWARE_TESTS.md` (67 checks;
   first `sudo usermod -aG dialout $USER`, PulseView), demo video (`docs/demo/VIDEO_SCRIPT.md`).
   Every new check that needs the board, logic analyser or USB cable goes into that list.
3. Optional, small: debug test gaps (mutation/RESULTS.txt #89, #130).

**Key facts / decisions to remember**
- Final config (src/config.json, commented): SRAMs at x 868.84/1295.96 FS, no Metal4 obstruction,
  per-layer routing adjustments (Metal2 to Metal4), calibrated LAYERS_RC, post-GRT repair,
  Project.ClearFillers, flop register file (latch option exists, off).
- Space, if a later version needs it: every one of the 5,519 flip-flops has its own tie-high cell on
  its reset pin (40,000 um2, 4.4% of the cell rows); sharing them is the cheapest saving. Not tried.
- GitHub cancels a job after 6 h. Pushes to `explore-routing` are pre-approved; everything else on
  GitHub needs permission each time.
- PC reboots kill local runs: relaunch from `runs/INDEX.txt`; check `safe-to-restart.sh` first.

---
# History (newest first; older blocks below are not current)

## State block up to 2026-12-22 18:25 (chip closure, day log)

**For a new session / account:** read `CLAUDE.md` (rules: GitHub permission per action, no AI
attribution, C only, no installs, no feature cuts without asking, long runs via
`scripts/detach.sh`), then this block, then `runs/INDEX.txt` (main + every
`.claude/worktrees/agent-*/runs/INDEX.txt`) for jobs that finished or died. Owner's local tools
(untracked): `scripts/safe-to-restart.sh`, `./view-layout.sh` (KLayout), `./view-magic.sh` (Magic).

**Where the chip is**
- Last pushed main = `1cd0faa`: passed EVERY official Tiny Tapeout CI job (gds, precheck,
  gl_test, viewer; run 49620049692). Locally signed off: DRT 0, LVS/antenna pass, 60 MHz met all
  corners (slow +0.18 ns), 11/11 gate-level suites on the final netlist, EQY 927/927 post-layout,
  IR drop worst 2.77%.
- Local main (NOT yet pushed) adds, both owner-approved:
  1. IR-drop report back on with the GDS-checked SRAM LEF (`89f8ffd`; CI-verified on
     explore-routing `0f64e24`, run 49722746268: gds/precheck/gl_test pass).
  2. Z's SPI/I2C **target (device) roles** = external clock CFG[21]/FRAME CFG[22] + cycle-exact
     registered pin selects (merged; local full flow rc=0, setup +0.22 ns, 6 test steps + 4 formal).
  Plus docs: final write-up, README, info.yaml (OWNER placeholders), demo script, checklist.

**Verification of local main (Z feature + IR-drop report on)** — results in main repo `runs/`:
- `harden_combined` PASS: full local flow rc=0, DRT 0, LVS + antenna pass, setup +0.22 ns slow /
  +6.39 typ, hold met (+0.04), std-cell util 75.9%, in-flow IR report runs: VPWR 0.45 mV,
  VGND 0.45 mV worst drop (typ).
- `rvfi_z` PASS (riscv-formal). `regress_z`: 141 suites PASS; the only FAIL was 2 model tests
  (ELF read race while the parallel regression rebuilt the same ELF); `pytest model/tests` alone:
  758/758 PASS.
- Formal on local main: 14/14 reported proofs PASS (crc, isolation, mmio, pinmux, spi_dbg bmc+prove;
  port_bmc depth 24; ports bmc + bounded prove (pin-select equivalence); regfile_equiv). The
  unbounded port_prove was stopped by the owner (2026-12-21) and is not part of the reported
  results; the owner handles it separately. Full regression SIM=both: 142/142 PASS (with the
  ELF-race fix 618142a).
**Hold fix saga (2026-12-21/22).** CI of main 0d65261 failed gds on hold: one path
spi_wdata[11] -> DMEM A_DIN missed by 19 ps (fast); everything else passed. Local had +0.043 ns.
- Chip-wide hold margin 0.1 (main 27a1ef4, pushed): CI on main AND explore b49bc2b were CANCELLED
  at GitHub's 6 h limit (detailed routing too slow); local build plateaued at ~85 DRT, stopped.
- Chip-wide margin 0.08 (local main 6394e67, NOT pushed; worktree .claude/worktrees/hold008):
  routed (4 antenna/reroute rounds) but FAILED timing: hold -0.295 ns (81 paths, mostly SRAM
  inputs), setup -0.92 ns. Lesson: chip-wide margin adds ~2,000 cells, crowding breaks timing.
- Split margin PL 0.05 / GRT 0.1: CI on explore-routing 148132a (watcher runs/ci_split.done).
- **Targeted fix (running locally):** margins 0.05 + `src/pnr.sdc` (base SDC + extra hold clock
  uncertainty on the two SRAM A_CLK pins only; signoff SDC unchanged). Two variants:
  +0.10 (branch hold-tgt10, `.claude/worktrees/tgt10/runs/harden_tgt10.done`) and +0.20
  (hold-tgt20). Verified in STA that the setting moves only SRAM-input slacks.
- Owner's plan: push the passing variant(s) so CI can compare; owner picks which to keep.
  Every push to main still needs explicit permission.
Logs of the failed run: ~/Downloads/logs_137096946320.zip (GDS_logs.zip there is now the 148132a run's).

**Autopilot result (2026-12-22 04:26, runs/autopilot.log):** pick = tgt20; pushed to main: yes (73affe8).
- tgt10: rc=1 route_drc=0 magic_drc=None klayout_drc=None lvs=0 antenna_nets=0 setup_vios=10 hold_vios=1 setup_ws=-0.02776090547127914 hold_ws=-0.00686495324462133 -> FAIL
- tgt20: rc=0 route_drc=0 magic_drc=None klayout_drc=None lvs=0 antenna_nets=0 setup_vios=0 hold_vios=0 setup_ws=0.07393552646055672 hold_ws=0.03211031531556036 -> PASS
- pick: 20
- PUSHED main 73affe8
- gl-test rc=0 passed 11/11
- eqy rc=0 EQY  4:26:45 [metronome] Successfully proved equivalence of partition tt_um_metronome_protocol_emu.u_top.u_dmem.g_1k.u_mem.A_REN EQY  4:26:45 [metronome] Successfully proved designs equivalent EQY  4:26:45 [metronome] DONE (PASS, rc=0) 
- Next: read the official CI of main (scripts/ci-watch.sh <sha> gds) and the split-margin CI (explore-routing 148132a, run 50873792132); owner decides which to keep.

**CI results 2026-12-22 (read 10:20): NEITHER hold fix has passed CI.**
- main 73affe8 (tgt20), gds run 50911696002: CANCELLED at GitHub's 6 h job limit inside Build GDS;
  precheck, gl_test, viewer skipped. The same config passes locally (rc=0, GL 11/11, EQY PASS).
- explore-routing 148132a (split margin), gds run 50873792132: FAILED, exit code 1 after 5 h 59 min
  48 s: final timing (setup AND hold) failed; routing 0, LVS clean. It added 1,917 hold cells after
  global routing (tgt20: 10). Ruled out.
  Final timing (GDS_logs): setup -1.84 ns, 374 paths (slow corner); hold -0.073 ns, 20 paths (fast);
  every failure is flop-to-flop, no SRAM pins.
- Chip's critical setup path in every build checked: MMIO-load writeback, mt_core `w_fault` /
  mt_top `mmio_addr` -> MMIO read data -> register-file write, ~48 cells. tgt20 has only +0.074 ns
  there (tgt10 failed on it by 0.028). Possible later RTL speed-up; not started, needs the owner's OK.
- Last main commit with every CI job green is still 1cd0faa (before the target roles).
- Detailed-routing CPU (sum of DRT-0267 lines, relative use only): tgt20 39.3 h, tgt10 36.5 h,
  0.08 52.5 h locally; CI run 0d65261 29.7 h (that whole job took 4.63 h).
- Corrections: (1) signoff STA DOES include the extra SRAM hold uncertainty (PNR_SDC_FILE is also
  used at signoff), so it is stricter than normal; the last comment line in src/pnr.sdc is wrong,
  fix it with the next change. (2) The 0.08 build's hold failures were flop-to-flop, not SRAM
  inputs (0 of 63 at the fast corner); the earlier probe had no SPEF loaded. (3) tgt20 SRAM-input
  hold, fast corner, SPEF loaded: +0.066 DMEM / +0.103 IMEM with the extra 0.20, i.e. +0.266 /
  +0.303 ns under the normal 0.15 uncertainty.

**Now running (2026-12-22 10:55): get tgt20 to route inside GitHub's 6 h limit.**
- Where CI routing time goes (4 cores): the first four passes = 104-117 min; "stubborn tiles" passes
  = 80-140 min; the rest is small. 32k of the 48k first-pass violations are on Metal2 (63% used)
  while Metal4 (same direction) is 23% used.
- Fix under test: per-layer GRT_LAYER_ADJUSTMENTS that push wires from Metal2 to Metal4. Global
  routing alone on tgt20's placement: Metal2 demand -13..-26%, wire -3..-4%, overflow 0.
  Full local builds: `m2a` [.2,.35,.1,.1,.2] and `m2b` [.2,.45,.1,.05,.2] (branches route-m2a/m2b,
  .claude/worktrees/m2*/runs/harden_m2*.done). Compare with tgt20: passes 0-3 = 15.3 CPU-h.
  `m2b` is also in CI: explore-routing 2e7f423 (watcher runs/ci_m2b.done), pushed 2026-12-22 ~10:53
  after its pre-routing check (wire -4%, estimated setup better than tgt20). Owner rule 2026-12-22:
  while local builds run, CI-test the likeliest one on explore-routing in parallel.
- **Latch register file test (`latch`, branch route-latch = m2b + VERILOG_DEFINES MT_RF_LATCH, local:
  .claude/worktrees/latch/runs/harden_latch.done).** Why: 1,457 of tgt20's 2,401 hold cells hang on
  register-file flops, and the last ~3 ns of the critical path is the write-data fanout to 64 words;
  the latch version registers write data first. Adopting it is the OWNER'S decision: it uses
  lgcp_1 clock gates (on the PDK's exclude list), had a worse slow corner in the old floorplan, and
  needs its own sign-off (EQY setup assumes flops; regfile_equiv proves SRAM vs flop, not latch).
- **Registered register-file write (`rfpipe`, branch rfpipe = m2b + RTL change + setup repair margin
  0.3; builds in .claude/worktrees/rfpipe/runs/).** tgt20's path ranking (slow corner): register-file
  write 0.07 ns, register read 0.35-0.40, everything else >= 1.1. So mt_core now registers the
  write port (wb_en/hart/idx/data, ordinary flops, entry changes 1 cycle after W, no forwarding
  needed, retirement timing unchanged). Core suites pass; test/lockstep.py adjusted for the write
  stage. STILL TO DO: full regression (regress_rfpipe.done), formal (formal_iso.done, other proofs),
  gate-level, EQY. Owner welcomes RTL changes (2026-12-22); main still needs explicit permission.
- **`rfpipe` pushed to explore-routing 11:3x as round 14 (66e206d; result runs/ci_rfpipe.done)**,
  because before routing it was the best build: setup after repair +0.192 ns (m2b -0.027, tgt20
  +0.033), hold cells 1,085 (m2b 2,388), wire 2.94 m (m2b 3.14, latch 2.75). Pushed while the
  regression (22 suites passed, 0 failed) and formal proof were still running. Latch build:
  worst flop/SRAM slack about +0.01 ns (its logged WNS 0.000 is time borrowing, not margin).
- **Parallel pin mux (`pinpar`, branch pinpar = rfpipe + src/mt_pinmux.v; local build
  .claude/worktrees/pinpar/runs/harden_pinpar.done).** With the register file fixed, rfpipe's worst
  path became p_cfg -> pin mux -> pad registers (+0.026 ns in a re-measurement; the tool logged
  +0.192). The mux was an eight-stage chain; now each pad compares all eight sources at once.
  Block area 9,541 -> 4,898 um^2; no cycle change; proven equal to the old one (abc cec) and
  formal/pinmux.sby passes; pinmux + port suites pass.
- **`fastmem` (branch fastmem = pinpar + memory path; local build .claude/worktrees/fastmem/runs/
  harden_fastmem.done).** pinpar's own build reached routing at -0.019 ns: one path, data-SRAM
  A_WEN (stopped 11:55, superseded). Fix: maddr has its own adder (rs1 + load/store imm, proven equal
  to the ALU), and mt_sram drives A_WEN = we, A_REN = ~we (macro ignores both while A_MEN is low;
  liberty setup checks are "when A_MEN"). Quick suites pass. Regression/formal/GL/EQY still to do.
- rfpipe: formal/isolation.sby bmc + prove PASS on the write stage.
- **`fastmem` pushed to explore-routing as round 15 (970ad02; result runs/ci_fastmem.done).** Best timing
  before routing of any build: +0.308 ns logged (target 0.3 met, nothing left to repair), +0.213
  re-measured (rfpipe +0.026, latch +0.01, m2b -0.11). Wire 3.12 m (rfpipe 2.94), overflow 0.
  Only quick suites + the adder proof done so far: full regression, riscv-formal, GL, EQY to do.
- Routing CPU, first 3 passes: tgt20 13.8 h, m2b 4.9, latch 3.9, rfpipe 4.1 (local, machine shared).
- **Hardware checks: `fpga/HARDWARE_TESTS.md`** is the one list (owner's request, 2026-12-22): add every
  new check that needs the board, logic analyzer or USB cable there. Owner tests later. Open on the PC:
  `dialout` group, PulseView.
- **In progress, C only, chip unchanged, nothing pushed (19:45):** local branch `new-protocols`
  (worktree `.claude/worktrees/proto`) = main + `usb-c` + `eth-tx`, merged and tested together: model
  tests 825/825, RTL (Verilator) USB 3/3 and Ethernet 18/18. USB on the final layout's gates: typing and
  configuration PASS, descriptors running (`.claude/worktrees/usb/runs/usb_net.log`, also the FPGA
  netlist); Ethernet likewise (`.claude/worktrees/eth/runs/eth_net.log`). CAN: subagent on branch `can-c`.
  Next: merge CAN, full `scripts/run-tests.sh`, README/info/write-up texts (Ethernet receive: only
  +-5 ns edge jitter, so "short, clean link", not "standard-compliant"), merge to local main.
- **Stretch goals, checked 2026-12-22 evening:** 10BASE-T TRANSMIT works from C on the unchanged chip
  (PERIOD 3 = 20 Mbaud half-bits; two ports as TD+/TD-; 705-byte program; preamble, FCS, link-idle
  pulse correct on the ISS and in RTL lockstep): prototype on local branch `eth-tx`. Low-speed USB
  device in C looks possible (40 clocks per bit; a reply is due within 6.5 bit times = 260 clocks),
  NOT tried. Ethernet receive would need a chip change. Owner to decide what to build (C only).
- **main 84ff22e PASSED ALL OFFICIAL CI: gds, precheck, gl_test, viewer (gds run 51014992574, 2 h 31 min
  in total), test, docs.** Nothing is running. Backup fastmem (explore-routing 970ad02) passed all
  jobs too, but its gds run took 6 h 00 min in total (at the limit): rfpipe stays the design. The PC was
  restarted ~18:22 (no job was lost). Local main is 3+ commits ahead (notes, FPGA results): push them
  with the next documentation change, with the owner's permission. The waits listed below are over.
- **FINAL DESIGN MERGED INTO main AND PUSHED (2026-12-22 ~14:25, owner-approved).** main = rfpipe:
  same RTL/config as explore-routing 66e206d (all CI green), plus one corrected SDC comment. Local
  checks on it: gate-level 11/11, EQY 1,034/1,034, riscv-formal 44/44, isolation proof, regression,
  2,050 random port programs, full TT precheck, coverage 99.7/91.8/99.5, mutation mt_core 93.0%.
  FPGA netlist suites of the new 60 MHz bitstream: ALL 10 PASS (14:55; rfpipe/runs/fpga_result.txt);
  README/write-up updated on LOCAL main only, not pushed (needs the owner's permission).
  WAITING FOR: main's own CI (84ff22e, gds run 51014992574, ~16:30; if the laptop was off, read it
  from GitHub) (runs/ci_main_final.log). fastmem CI (970ad02) runs on as a backup.  Then: close the Claude terminal; NO shutdown (owner, 14:41).
  NEXT for the owner: board bring-up (fpga/README.md sections 2-3), demo video, write-up section 9,
  then tag v1.0 on a green main and the two forms (docs/SUBMISSION_CHECKLIST.md), by Jan 17.
  Small open items: two small debug
  test gaps (mutation/RESULTS.txt #89, #130).
- **OWNER APPROVED (2026-12-22, ~14:05): merge rfpipe into main and push main (this one push) once
  the remaining checks pass** (gl_rfpipe, quality_rfpipe; pc_fwd PASSED, riscv-formal 44/44), then
  (shutdown request withdrawn by the owner at 14:41: do not shut the laptop down).
- **`rfpipe` PASSED OFFICIAL CI (13:51): gds 2 h 09 min, precheck, gl_test, viewer all green**
  (explore-routing 66e206d, run 50986086388; test and docs workflows green too). Its src/, test/ and
  info.yaml are identical to branch rfpipe. NEXT: finish gl_rfpipe, pc_fwd_rfpipe, quality_rfpipe
  (mutation); update README / info.md / write-up numbers (6.1, 6.8, 5.5, 7) and the pnr.sdc comment;
  merge rfpipe into main (trial merge: no conflicts); ASK the owner before pushing main (one push,
  it starts a new ~2 h 10 min CI run). Other CI runs (ant30, m2b, fastmem) no longer matter.
- **LEADING CANDIDATE = `rfpipe`** (branch rfpipe; CI = explore-routing round 14, 66e206d, limit ~17:30).
  After routing it beats `fastmem` (+0.725 vs +0.196 ns setup slow, +0.039 vs +0.021 ns hold fast,
  wire 2.22 vs 2.38 m), although fastmem looked better before routing (+0.31 vs +0.19): do not rank
  builds on pre-routing slack differences of a few tenths of a ns. fastmem also passes and is the
  backup (CI round 15, 970ad02, limit ~18:05); its final GL/EQY only if it is chosen.
  rfpipe local: build rc=0, LVS clean, EQY PASS on the final netlist, regression 61/61, isolation
  PASS, riscv-formal 43/44 (pc_fwd running), GL running (runs/gl_rfpipe.done). Write-up 6.8 drafted
  on branch rfpipe. Local TT precheck: 7 checks pass; 3 KLayout DRC decks need a Ruby KLayout
  (downloading klayout 0.30.14 deb to tools/downloads, runs/dl_klayout.done; then runs/precheck.sh).
- **MODEL bug found and fixed (13:45), RTL unchanged:** the ISS and GPU ISS selected a port's in pin
  with the NEW CFG in the cycle of a CFG write; the RTL (always, also main) uses it one cycle later.
  Visible only with FRAME (false START/STOP in the model). 6 of the 50 random port programs that only
  scripts/coverage.sh ran failed on main too. Fix = branch rfpipe 823e9c7 (ports.py, gpu_iss.py, unit
  test, info.md note, new suite `ports_random` in run-tests.sh); 250 random programs + directed + model
  tests PASS after it. MUST go into main with rfpipe. TODO after mutation testing ends: same note
  (clear STATUS[11]/[12] after changing pins with FRAME) in sw/include/metronome.h.
- rfpipe also: full local TT precheck PASS incl. IHP DRC (tools/klayout-ruby); FPGA bitstreams rebuilt
  (fpga/out/build_60, build_50 in the worktree): 60 MHz WNS +0.061, 50 MHz +1.519 ns, 5,986 LUTs.
  Running (rfpipe/runs/*.done): gl_rfpipe, pc_fwd_rfpipe (yices; the -j2 run never started it),
  coverage_rfpipe, quality_rfpipe (mutation mt_core), portfuzz_rfpipe (1,800 more random programs).
- **`rfpipe` local build: ROUTED AND TIMING-CLEAN (12:56).** Setup slow corner +0.725 ns (tgt20
  +0.074), hold fast corner +0.039 (tgt20 +0.032), 0 routing / 0 antenna violations, wire 2.22 m
  (2.45), slew warnings 29 (55). Layout checks (DRC/LVS) running; then GL tests + EQY on its final
  netlist. Full regression 61/61, isolation proof PASS. Pre-routing slack estimates were pessimistic.
- `fastmem` local build: main routing reached 0 after 20 passes, antenna repair next. Verification:
  riscv-formal 44/44, isolation prove, ports + pinmux proofs PASS; EQY on the pre-route netlist PASS
  (1,034/1,034) after a setup fix in scripts/eqy.sh (branch fastmem: amend we + A_REN; needed for any
  build with the new mt_sram). riscv-formal in a worktree needs a private copy of tools/riscv-formal
  (through a symlink it would read main's src/).
- **Local `latch` and `m2b` builds stopped 12:14 to protect memory** (no .done files). The router's
  "stubborn tiles" stage grows to ~5 GB per build (seen in m2b and tgt20), so at most TWO local builds
  may be in detailed routing at once; running out could take every build down together (systemd-oomd).
  Passes at stop: latch 28982 15164 13660 2631 1005 495 296 230; m2b 34343 19802 18905 2888 855 462
  372 315 286 227 55 23 23 (stuck at 23; same design still runs in CI). Restart latch only if both
  rfpipe and fastmem fail.
- sizing_test result: setup WNS before routing -0.027 -> +0.151 ns on m2b's layout, wire unchanged.
- `latch` at post-CTS: 991 hold cells (m2b 2,388).
- `m2a` stopped 11:15: setup repair before routing gave up at -0.44 ns (m2b: -0.03, tgt20: +0.03).
  Lesson: check slow-corner WNS in the step-45 log before pushing, not only the typical corner.
- runs/sizing_test: post-GRT setup margin 0.3 (default 0.025) on m2b's layout.
- Dead ends: `ant30` (GRT_ANTENNA_REPAIR_MARGIN 30; its CI run d1b4cfe is still going, watcher
  runs/ci_ant30.done, but it enters detailed routing with the same layout as tgt20, so expect a
  timeout); `grt25` (0.25 on every layer: 18% more wire); PL_TARGET_DENSITY_PCT 65 (same placement).
- If one passes CI: owner approves the change for main (push needs explicit permission).

**Next steps**
1. main pushed 2026-12-21 (owner-approved) -> official CI running; read result with scripts/ci-watch.sh (~3-3.5 h on
   GitHub; the PC may be off during it). Then update write-up numbers (Z feature, IR report).
2. Owner-only: team names (`grep -rn OWNER info.yaml README.md`), review write-up section 9 (AI
   use), FPGA board bring-up (pin finder, demo; `fpga/README.md`), demo video
   (`docs/demo/VIDEO_SCRIPT.md`), tag + Tiny Tapeout form + competition form by 2027-01-18 AoE
   (`docs/SUBMISSION_CHECKLIST.md`).

**Cleanup 2026-12-21 (owner-approved):** all agent worktrees under `.claude/worktrees/` were
deleted (85 GB -> 21 GB). Every branch is kept (code history intact). Their evidence (reports,
metrics, logs, summaries, result tables, pictures, untracked files) is in
`archive/agent-evidence-2026-12-21.tar.zst` (211 MB, untracked; index + worktree->branch map in
`archive/README.txt`). Large layout databases were not kept (rebuild from the branch if needed).
`test/sim_build` (cache) removed; it rebuilds itself. Paths in older notes that point into
`.claude/worktrees/...` now live inside that archive.

**Key facts / decisions to remember**
- Final config (src/config.json, commented): SRAMs at x 868.84/1295.96 FS, no Metal4 obstruction,
  GRT adj 0.20, calibrated LAYERS_RC, MAX_TRANSITION 1.0, post-GRT repair, Project.ClearFillers,
  flop register file (latch option exists, off).
- One CI run ~3-3.5 h (6 h hard limit). Pushes to `explore-routing` are pre-approved (variant
  matrix + official build on that branch); everything else on GitHub needs permission each time.
- PC reboots kill local runs: relaunch from `runs/INDEX.txt`; check `safe-to-restart.sh` first.


## Docs: target roles + IR report in write-up, info.md, README (2026-12-21)

- WRITEUP.md: new 4.5 (SPI/I2C target roles), external-clock formal bullet, 6.1 table with the
  final-main local flow (+0.22/+6.39/+9.81 ns, hold +0.04, util 75.9%, in-flow IR 0.45 mV) next to
  1cd0faa, 6.5/6.7 updated (009fe08, IR report CI run 49722746268, 89f8ffd); old preliminary
  paragraph removed; trimmed to ~6000 words. info.md: CFG[21]/[22], STATUS[11]/[12], timing
  limits, demo pins, physical-design/IR note. README: target roles, verification rows. TODO: CI
  result of the final main; formal_z on merged main.

## Submission readiness (2026-12-16)

- info.yaml: author/discord are OWNER placeholders; SPI pins labelled "(load/debug)"; source_files
  order left as in the CI-passing build (only docs fields changed). TT `--check-docs` passes
  offline (PDF needs pandoc/typst, CI only). README.md rewritten as the front page (quick start,
  repo map, verification table incl. CI pass on 1cd0faa, gate-level 11/11 + EQY 927/927
  post-layout, IR drop 2.77%). New: docs/SUBMISSION_CHECKLIST.md, docs/demo/VIDEO_SCRIPT.md,
  docs/demo/img/*.png (from the sim VCDs via scripts/render-waves.py).
- NEXT (owner): team names (info.yaml, README, write-up), write-up section 9 review, IR-report
  decision, record the hardware shots of the video, tag + TT and competition forms.
## Write-up: final physical design (2026-12-16)

- WRITEUP.md section 6 rewritten for the final chip (CI run 49620049692 all green; local sign-off;
  routing/LVS/timing/latch/IR story) plus 5.7, 8, 9, appendix. Numbers added from the local
  sign-off run (IR worktree agent-aebb8ed88016a15d4, runs/wokwi/final/metrics.json): std-cell
  utilization 72.8% (79.1% incl. SRAMs); IR (verif/irdrop/results/summary.md there): worst 2.77%
  = fast/stress/EDGE_T, typ/default/EDGE2 0.55%. TODO: CI result of the patched-LEF IR build;
  external-clock (009fe08) full build; owner merge decisions.

## LVS blocker: root cause found and fixed (2026-12-15, worktree agent-abfcac342e4c314fc)

- Cause (real shorts, not a netgen setup issue): OpenROAD.FillInsertion runs AFTER detailed
  routing and fills empty sites with sg13cmos5l_decap_4/_8, whose Metal1 VDD/VSS fingers span
  most of the cell height. With RT_MIN_LAYER Metal1 the router runs Metal1 wires through empty
  sites, so ~4.5k decaps landed on signal wires: VPWR, VGND and ~2.6k signal nets merged
  (layout 42,718 nets vs 45,338; devices equal). check_power_grid on the final ODB shows the same
  as >10k PSM-0043 Metal1 "Shorted shape" items; every sampled site was a decap_8 filler.
  The "fill_1/fill_2 disconnected node VDD/VSS" lines are noise (rail-only cells).
- Fix (no feature change, decaps kept wherever they fit): new plugin step Project.ClearFillers
  (odb_fill_clear.py, librelane_plugin_sram_pdn.py) after OpenROAD.FillInsertion: each filler with
  Metal1 beyond its rails is checked against all signal Metal1 shapes grown by the Metal1 spacing
  (0.18 um); clashing ones are refilled with the widest clear decap, else fill_2/fill_1. Then
  Project.WriteViews (a registered copy of OpenROAD.WriteViews) rewrites the netlists LVS uses.
  src/config.json meta: "+OpenROAD.FillInsertion": "Project.ClearFillers",
  "+Project.ClearFillers": "Project.WriteViews".
- Evidence (local, P2's full_right_ff = flop RF + SRAMs right, resumed from FillInsertion):
  4,497 of 16,608 decaps refilled (493 decap_4 kept inside them); Netgen "Circuits match
  uniquely" (45,596 devices / 45,338 nets both sides). runs/lvs_ff3 in this worktree; the
  unfixed resume runs/lvs_ff reproduces the CI failure. Remaining flow error there: slow-corner
  setup (WNS -8.09 ns, 3,514 endpoints at 16.667 ns; typ +1.21, fast +6.66) -- timing, not LVS.
- PSM-0069: at GeneratePDN it is expected (SRAM VDD!/VDDARRAY!/VSS! get power only in
  Project.ExtendPowerStripes). After that step and on the final ODB: VGND "all shapes connected";
  VPWR reports no unconnected shape/instance, only 33 "shorts" to the SRAM LEF's Metal4 OBS band
  (macro y 39.085-45.205). KLayout on the SRAM GDS: in that band the VDD!/VDDARRAY! columns have a
  gap (38.825-45.465) and no Metal4; the stripe bridges VDD! and VDDARRAY! (both VPWR, intended).
  So no real power disconnect; LVS (VPWR/VGND pin counts equal incl. SRAM supply pins) agrees.
- Local tools: tools/magic + tools/netgen were non-Tcl builds ("Unknown option -noconsole").
  scripts/build-magic-netgen-tcl.sh rebuilt both from the existing sources against tools/eda's
  Tcl 8.6 into tools/magic-tcl, tools/netgen-tcl (no download); scripts/harden-local.sh and
  scripts/pe/lvs/flow.sh use them. Resume a run: copy it, delete the failed step dirs, flow.sh
  <rundir> <cfg> --from <Step.Id> (scripts/pe/lvs/resume_after_fill.sh does it for FillInsertion).
- CI: explore-routing round 6 pushed (0da0a07): L_a20 + F_a20 + the official gds/precheck on the
  branch config (latch + right + adj 0.20), all with the fix. Read: scripts/pe/explore/poll.sh
  0da0a07 (in a checkout of explore-routing). Local latch check queued: runs/lvs_lat (waits for
  P2's full_right to finish routing, then resumes from FillInsertion with the fix).
- NEXT: confirm round 6 (LVS + precheck DRC, incl. Metal1 density with fewer decaps) -> apply this
  worktree's fix to main (commits fa85426, 599bf71, 4d0c565) together with the final floorplan ->
  timing decision (slow-corner setup) -> owner pushes main.

## Write-up update (2026-12-15)

- docs/writeup/WRITEUP.md: verification (EQY 927/927 and how the 51 were closed, ngspice I2C pad
  check with the 4 mA-pad VOL finding, mutation incl. mt_port 92.5%, gate-level 9/10), I2C rates
  366/93.75 kHz and why, FPGA (bitstreams, timing, verified pins, analyzer grouping), gds #4/#5
  failures and the tool-version lesson, AI lessons; tightened to ~5.9k words incl. headings.
  docs/info.md: new I2C rates and the 4.7k pull-up recommendation. TODOs in the appendix.

## EQY on the final post-layout netlist: 927/927 (2026-12-16)

- `scripts/eqy.sh runs/final_local.nl.v` (main repo; = final/nl of the local hardening run):
  all 927 partitions proved, rc=0, 6.5 min of EQY with JOBS=8 (7 min total). It had stopped
  before EQY ("cell _58069_ not found"): `eqy_copies.py` removed copy cells with a regex for
  Yosys' netlist layout only; OpenROAD writes the first pin on the instance line. Fixed (any
  layout), and the copy search now ignores drive strength (the resizer may size a copy and its
  original differently); copies are found by function/inputs, never by cell name.
- The imem A_WEN pin net is a resizer buffer output there (net3707): `eqy_srampins.py` now
  counts OpenROAD's net123 names as unnamed, so it gets the shared name and the amend works
  (before: 926/927, A_REN failed).
- Physical-only cells (fill/decap/antenna...) have no outputs in the Liberty file and vanish on
  flattening; CTS/resizer buffers and dlygate hold cells are identities by their Liberty
  functions. Nothing excluded.
- Synthesized netlist regression with the same script: 927/927 PASS (rc=0).

## EQY proves every partition (2026-12-15)

- `scripts/eqy.sh` on a fresh AREA 2 netlist of main: all 927 partitions proved (PASS), 4.5 min
  with JOBS=3 (main's script on the same netlist: 877 of 928 proved, 51 not: 40 start_pc, 4 sh_tx, 4 SRAM enables,
  spi_miso, u_spi.tx, crc_value). No partition excluded; the three causes of the old failures and
  their fixes are in the script header:
  - 18 unnamed register copies made by synthesis (memory_dff: mmio_addr[3:2] for START_PC,
    tx_rd/rx_rd of each port for the FIFO reads): new `scripts/eqy_copies.py` finds them; a sat
    proof (in eqy.sh, every flop output free) shows each loads exactly what its original loads;
    EQY then checks the netlist with each copy replaced by its original (fixed 40 start_pc,
    4 sh_tx, and the partition named crc_value, which also holds the register file: its
    write data includes RX FIFO reads).
  - spi_miso/uo_out[7] (spi_miso, u_spi.tx): two names of one net, ordered differently by EQY on
    the two sides; the gate side hides the non-port name.
  - SRAM A_WEN/A_REN: the netlist derives them from the logic behind en and A_WEN, which are
    compared cut points; `[partition] amend` adds that logic (`scripts/eqy_srampins.py` gives
    the pin nets the same name on both sides).
- Next: run it on the CI netlist (`final/nl/*.nl.v`) once gds is green.

## I2C presets re-timed for slow (RC) rises (2026-12-14)

- Analog review: at 400 kHz the old sda_delay (50 cycles = 0.83 us) left ~67 ns of tVD;DAT
  (0.9 us) for SDA to rise (RC <= 58 ns; a 2.2k x 100 pF bus is 220 ns). Checking every timing
  with a rise of 1.2*RC (to 70%) also showed tHIGH (0.47 us < 0.6) failing at 400 kHz, and at
  100 kHz tVD (3.70 > 3.45 us), tHIGH (3.80 < 4.0) and tSU;STA/tBUF (3.80 < 4.7) failing with
  RC = 1 us; i2c_stop() read the bus back only 8 cycles after releasing SDA.
- New presets (sw/lib/i2c.c header has the rules and arithmetic), all SCL 50% low (sub=2):
  400 kHz P=164 (366 kHz) d=28 tc=120 (budget RC 300 ns: tVD 0.827 us, tHIGH 1.007 us);
  100 kHz P=640 (93.75 kHz) d=105 tc=372 (budget RC 1 us: tVD 2.95 us, tHIGH 4.13 us);
  sim P=48 d=10 tc=32. Driver: STOP reads back at ts+3tc; repeated START gives SDA tc to rise
  before SCL is released.
- test_i2c.py: preset_rules()/check_preset_rules() assert the rules at RC 0 and at the budget
  (incl. d + 1.2*RC <= tVD max); the EEPROM runs use I2cBus(rise_ns=...) (rising edges late
  by 1.2*RC: 22 / 72 / 4 cycles) and the measured tVD;DAT/tHIGH etc. include the rise.

## Local full hardening (2026-12-14) — blocked on one tool download (owner decides)

- Root cause of the local step-12 failure ("Failed STA ... invalid command name sta::scenes"):
  NOT a config/path problem. tools/eda's OpenROAD is a 2022 build (f12e2f4, OpenSTA 2.3.1);
  LibreLane 3.1.0rc1 pins lln-openroad 26.4.* (CI uses it inside ghcr.io/librelane/librelane:
  3.1.0rc1). Shimming is not viable: after patching scenes, report_checks -group_path_count
  failed, then Floorplan failed (no insert_tiecells); cut_rows, write_timing_model,
  report_parasitic_annotation and utl metrics are missing too. No newer OpenROAD exists anywhere
  on disk (checked caches); the rest of the stack is fine (pyosys 0.71, KLayout 0.30.14, Magic,
  Netgen, Verilator, PDK). scripts/place-estimate.sh / route-estimate.sh use this same 2022
  build with their own Tcl (hence "~2x more pessimistic than CI" in detailed routing).
- scripts/harden-local.sh now works from a worktree (uses the main checkout's tools/ and env)
  and fails fast with exit 3 and the fix if openroad/sta are too old.
- **Fix needs network, so owner approval:** `tools/tt-venv/bin/pip install 'lln-openroad==26.4.*'`
  (tt-venv/bin is first on PATH in harden-local.sh; unverified offline whether it ships a cp314
  wheel and a standalone `sta`, the preflight checks both). Then
  `scripts/detach.sh harden scripts/harden-local.sh` (~8 threads, watch RAM).

## Session 19 (2026-12-16 afternoon) (history)

- IR-drop fix CI-VERIFIED (explore-routing 0f64e24, run 49722746268: gds, precheck, gl_test,
  viewer all pass with the GDS-checked SRAM LEF + RUN_IRDROP_REPORT true). ADOPTED on main
  (89f8ffd, owner-approved). The explore variant irfix_check "failed" only because the explore
  harness built from its own old base config (numbers = gds #5); not a test of the fix.
- Z's external-clock SPI/I2C target roles MERGED into main (owner-approved): local full flow rc=0
  (DRT 0, LVS + antenna pass, setup +0.22 slow / hold met), 6 test steps + 4 formal pass.
- Running detached (main repo runs/): regress_z (SIM=both), formal_z, rvfi_z, harden_combined
  (full local build of main = Z + IR fix). NEXT: when all pass, ask owner to push main -> CI.
- Not yet pushed: everything since 1cd0faa (incl. safe-to-restart untracking, write-up, R3 docs).

## Session 18 end (2026-12-16 05:15, PC shut down by owner request) (history)

- **CI on main 1cd0faa PASSED EVERYTHING: gds, precheck, gl_test, viewer** (run 49620049692).
  The chip on main is tapeout-ready. Local sign-off also complete (see below).
- IR-drop "close the gap" WORKS (IR worktree agent-aebb8ed88016a15d4, runs/irfix2, rc=0): with the
  GDS-checked patched SRAM LEF (verif/irdrop/RM_IHPSG13_1P_1024x32_c2_bm_bist.noband.lef) the flow
  runs WITH the IR-drop report: 0 PSM-0069, VPWR worst drop 0.52 mV, VGND 0.89 mV (typ), DRT 0, LVS
  + antenna pass, timing identical. OWNER DECISION next: adopt patched LEF + RUN_IRDROP_REPORT true
  on main (then one CI run to confirm precheck).
- Z (external clock, worktree agent-a33f4ade4c908f1b0): routes + LVS pass with the final config
  but timing fails (slow -0.87 ns, hold -0.14 ns); commit 009fe08 applies TM's cycle-exact
  registered one-hot pin select — NOT yet verified or built (agent hit the usage limit). Its
  unbounded port_prove ran 4.5 h without a verdict and was stopped (BMC passed). Resume Z next.
- Remaining work: owner decisions (patched LEF / IR report; Z merge after timing), write-up
  final numbers, R3 submission readiness (paused WIP f6277eb), team names, hardware demo.

## Session 18 (2026-12-16 night) (history)

- FINAL CONFIG PUSHED to main (1cd0faa; owner-approved): CI-verified F_all (SRAMs right, GRT 0.20,
  calibrated LAYERS_RC, MAX_TRANSITION 1.0, post-GRT repair, ClearFillers, RUN_IRDROP_REPORT false
  (owner decision), flop RF, no RTL change). CI gds/precheck/gl_test running: runs/ci_main_1cd0.done.
- Local: IR's full build of main (worktree agent-aebb8ed88016a15d4, harden_final) -> queued
  sign-off runs/signoff_local.sh (gl-test 11 suites + EQY on the final netlist) starts after it.
  Z's full build + formal with the final config (worktree agent-a33f4ade4c908f1b0; tests 6/6 pass).
- LOCAL SIGN-OFF OF main's FINAL LAYOUT COMPLETE (2026-12-16 03:17): full flow rc=0 (DRT 0,
  antenna pass, LVS pass, setup met all corners: slow +0.18, typ +6.45, fast +9.78 ns; hold met),
  all 11 gate-level suites PASS on the post-layout netlist (runs/signoff_local.log), EQY 927/927 on
  the post-layout netlist (merged 5a97e6b), IR drop worst 2.77% of VDD over 30 cases, power grid
  fully connected with the GDS-checked SRAM LEF (IR worktree runs/irdrop.log, verif/irdrop/).
- Z (external clock) with the final config: routes, LVS pass, but slow setup -0.87 ns (130),
  hold -0.14 ns (6). Z resumed to apply cycle-exact select restructuring (TM 86f0ddc) and re-run.
- irfix (IR's "turn the IR-drop report back on" experiment, patched SRAM LEF) was STOPPED at the
  owner's request to free resources; rerun later: in IR's worktree, scripts in verif/irdrop/
  (commit 940e3dd). The separate IR-drop analysis on the final layout is still to run.
- Owner viewers (untracked): ./view-layout.sh (KLayout, newest GDS or in-progress DEF),
  ./view-magic.sh (Magic; NVIDIA OGL -> iGPU OGL -> Cairo fallback; MAGIC_DISPLAY=IGPU|XR).

## Session 17 end (2026-12-15, PC SHUTDOWN) (history)

- The owner shut the PC down: every local run died. Relaunch what's needed (scripts/detach.sh):
  P2's latch full build (worktree agent-a2e21667a12ee504e, full_right) + LV's queued lvs_lat
  (worktree agent-abfcac342e4c314fc, waits on full_right), and agent TM's timing study runs
  (worktree agent-a63ed25bbf38d9f2d). GitHub runs are unaffected: explore-routing round 6
  (0da0a07: LVS fix on L_a20/F_a20 + official gds/precheck) — read with
  scripts/pe/explore/poll.sh 0da0a07 (in V2's or LV's worktree).
- TM timing findings (WIP 86f0ddc, worktree agent-a63ed25bbf38d9f2d): the -8 ns is mostly a
  PARASITIC-ESTIMATE ERROR: pre-route wire load from the tech LEF 0.07-0.09 fF/um vs routed SPEF
  0.19 fF/um (R ~2.5x), so the resizer thought timing was met (+0.055 post-CTS). Fix candidates
  (same-feature): calibrated LAYERS_RC + MAX_TRANSITION_CONSTRAINT 1.0 + post-GRT repair (local
  estimate -0.10/-0.135 ns). Failing groups: now->RF write-enable (WAIT_UNTIL subtract), port
  CFG->claim chain->in-pin (55 levels), X-stage ALU->mmio_wdata/DMEM (SLT bit 0 in address path),
  IMEM->RF read (SRAM 7.25 ns slow). Cycle-exact RTL fixes: registered one-hot in-pin select (done
  in TM's worktree, regression SIM=both pass, formal partial), maddr own adder, WAIT_UNTIL sign
  precompute (not done). GitHub rounds 7 (63514dd) + 8 (125d4c9) running: bash runs/ex/poll.sh
  <sha> in TM's worktree. Also: Verilator waiver for fpga/pinfind (SIM=both build) in TM's branch.
- State: verification complete on main (regression SIM=both, formal, rvfi, gate-level 10/10, EQY
  927/927). Routing solved (SRAMs right). LVS fixed (merged). Remaining blocker: slow-corner
  setup -8.09 ns post-route (agent TM). Owner decisions pending: latch RF; clock if needed.
  IR-drop report: LV proved its PSM-0069 items are harmless SRAM-LEF artifacts, but the step still
  fails the flow -> owner decision needed again: RUN_IRDROP_REPORT false, or fix the LEF band.

## Session 16 end (2026-12-15, ~11:00) (history)

- FIRST: read runs/INDEX.txt in main + every agent worktree (scripts/safe-to-restart.sh).
  Detached at stop: P2 (worktree agent-a2e21667a12ee504e): full_right (latch + right floorplan),
  full_right_ff (flops + right floorplan), step-38 checks f_old_right_ff / f_flops_right_ff /
  f_ext_right_ff; V2 (worktree agent-ae14df9c9852d023e): full_L_a20 + watchers, and its GitHub
  round on explore-routing (read with scripts/pe/explore/poll.sh <sha> there); main: formal_rvfi;
  gate-level worktree agent-accbaa78ad17f9f2b: gl_i2c_clean (i2c_400k/100k + uart_echo, new presets).
- Done this session: formal suite on main PASS (formal_all), port_mutants recorded (1eac584,
  10/10 applied killed), gate-level I2C "failures" explained (two runs mixed in one log; gates
  show the new 164/640-cycle timings).
- V2 at stop (WIP 8a12aa0): ROUTING SOLVED with SRAMs at x 868.84/1295.96 FS (DRT 0 in every CI
  run: flop, latch, ext-clock, Metal2-4; also at the default 0.30 adj; 0.20 fastest). NEW BLOCKER:
  LVS fails on every run that finishes routing (flop 2,785 errors, latch ~3,830), cause unknown
  (suspects: SRAM blackbox/power pins VDD!/VDDARRAY!/VSS! in netgen, extended stripes). Round 5
  (commit 2682948 on explore-routing, 15 variants + official gds on branch config) adds LVS detail
  + timing to annotations: poll.sh 2682948 in V2's worktree. Only watcher watch6 runs locally.
  IR-drop step fails PSM-0069 on every floorplan (LEF band, no real metal).
- Session 17 (2026-12-15 15:15): formal_rvfi PASS on main; gate-level clean re-run PASS (i2c_400k,
  i2c_100k, uart_echo with new presets) -> all 10 gate-level suites pass. Round 5: all right-side
  variants route; LVS fails everywhere (fill-cell VDD/VSS "disconnected" lines + ~2.8-4.2k errors).
  IR-drop-off recommendation WITHDRAWN until PSM-0069 is shown not to be a real disconnect.
  Local Magic too old for LibreLane 3.1 ("-noconsole") -> local LVS impossible until fixed.
  Agent LV (worktree agent-abfcac342e4c314fc) fixes local Magic/Netgen + diagnoses LVS; owner asked
  to download GDS_logs artifact of run 49466494268.
- LVS FIXED (merged 5efcc56): real shorts — FillInsertion placed decap fillers over Metal1 signal
  wires (RT_MIN_LAYER Metal1). Project.ClearFillers (odb_fill_clear.py) swaps clashing fillers;
  Project.WriteViews rewrites netlists. Local LVS: "Circuits match uniquely". PSM-0069 = no real
  disconnect (33 stripe crossings of the SRAM LEF band, VDD!/VDDARRAY! both VPWR). Local Magic/
  Netgen rebuilt with Tcl (tools/magic-tcl, netgen-tcl; scripts/build-magic-netgen-tcl.sh).
  CI round 6 on explore-routing (0da0a07) checks the fix + official precheck.
- NEW BLOCKER: slow-corner SETUP after real routing with SRAMs on the right: WNS -8.09 ns, 3,514
  endpoints (typ +1.21, fast +6.66). Agent TM (worktree agent-a63ed25bbf38d9f2d) does the wide
  same-feature timing study; owner decides any clock change.
- NEXT: diagnose LVS (round-5 annotations or P2's local builds' *-netgen-lvs/reports/lvs.netgen.rpt);
  compare latch vs flop right-side builds -> owner decides latch + IR-drop report ->
  apply final config to main -> ask owner to push main -> CI gds/precheck/gl_test -> sign-off
  (gl-test + eqy on CI netlist) -> Z decision -> final write-up -> resume R3.

## Session 15 end (2026-12-15, ~01:20) (history)

- FIRST: read runs/INDEX.txt in main and every agent worktree (scripts/safe-to-restart.sh lists
  what still runs). Detached at stop: main runs/formal_all + formal_rvfi (full formal on main);
  gate-level in .claude/worktrees/agent-accbaa78ad17f9f2b/runs/gl_uart_echo + gl_i2c_new (I2C
  suites + all_four with the NEW presets on main's netlist); V2 + P2 runs in their worktrees;
  V2's GitHub matrix on branch explore-routing (read annotations via public API).
- Merged this session: EQY 927/927 (c7e053b), FPGA final (bitstreams 60/50 MHz, pins verified,
  pin finder; d9fbc95), analog I2C check + 4 mA pad finding (228b909, a24ef5d), write-up refresh
  (8bc7595), run-tests SIM=both fix (acd9e3c). Full regression SIM=both on main: 128/128 PASS.
- V2 BREAKTHROUGH (WIP b4a02d8; details scripts/pe/route-sweep-results.md on its branch): in CI,
  only "SRAMs at the RIGHT end" routes: m1_right (flop RF, all features) DRT 0 after 12 iters, 185
  min; m1_latch_right DRT 0 after 6 iters, 91 min. Left-side variants stall on Metal4 shorts over
  DMEM (GRT routes through it). Metal4 obstruction only adds shorts. Right-side runs then failed
  only in the IR-drop report (PSM-0069 from the SRAM LEF's Metal4 band; KLayout shows no real metal)
  -> candidate sets RUN_IRDROP_REPORT false: OWNER MUST APPROVE (turns off a report; DRC/LVS
  precheck still check real layout). Best candidate config (branch 7bb6a36): SRAMs x 868.84 /
  1295.96 FS, no obstruction, RT_MIN_LAYER Metal1, GRT_LAYER_ADJUSTMENTS 0.15 x5, irdrop off.
  Round-3/4 CI runs (68b6ab6, 7bb6a36 incl. external-clock + latch variants) pending: read with
  scripts/pe/explore/poll.sh <sha> (V2's worktree). Pushing explore-routing also uploaded main's
  41 unpushed commits on that branch only (main on GitHub unchanged).
- P2 (WIP 793d232, config commit 4538afe): the LATCH register file (VERILOG_DEFINES MT_RF_LATCH)
  makes step-38 placement converge robustly on main + 3 perturbed netlists (hold buffers 3,600 ->
  1,600, util 78.8 -> 69.1%); padding/displacement/routability/diamond options rejected. Also cuts
  GRT overflow 13.4k -> 3.2k. Cost: slow-corner setup estimate worse (538 vs 65 failing endpoints
  mid-flow; final STA pending). Full local build full_lat (latch, OLD left-side floorplan) running
  detached in P2's worktree (runs/full_lat.done). NEXT: combine with V2's right-side floorplan
  (V2's CI m1_latch_right already routed to 0 in 91 min) -> likely final config; owner decides on
  latch (timing) + IR-drop report.
- R3 submission readiness PAUSED by owner (WIP f6277eb, worktree agent-a762e7f2d11e07a26, NOT
  merged): info.yaml order + OWNER placeholders, TT docs check passes offline, README front page,
  docs/demo/VIDEO_SCRIPT.md (7 shots) + scripts/render-waves.py + docs/demo/img/,
  docs/SUBMISSION_CHECKLIST.md. Resume near submission (update numbers after the final build).
- Critical path unchanged: routing (V2) + placement margin (P2). No push to main pending; any
  push to main needs owner permission (explore-routing pushes are pre-approved).

## Session 14 (2026-12-14 evening) (history)

- CI gds #5 (ee69fc8, Metal1 routing + Metal4 obstruction over SRAMs) CANCELLED at 6 h in detailed
  routing: placement passed; GRT Metal1 capacity only 17,697 (102.5%), M3 92.6%, total overflow
  12,165 (worse than #4); DRT stuck ~14,450, dominated by ~13,900 METAL4 SHORTS (the obstruction).
  Log: ci-logs/gds5_3_gds.txt. Lesson: V's estimator used the 2022 OpenROAD and mis-modelled
  Metal1; OpenROAD 26.4 (= CI) is now local, so local checks should match CI from now on.
- Owner pre-approved pushes to branch `explore-routing` (CLAUDE.md). Agent V2 (worktree
  agent-ae14df9c9852d023e) builds an explore.yml matrix workflow there (variants in parallel on
  GitHub runners, metrics as public check-run annotations) + local 26.4 reproduction; goal: config
  that routes in CI under 6 h with all features. P2 still on the placement-margin fix.
- Owner idea noted: GitHub Pro (student) + public repo -> many free parallel runners.

## Session 13 end (2026-12-14, midday) (history)

- FIRST: read runs/INDEX.txt in main and every .claude/worktrees/agent-*/runs/INDEX.txt
  (scripts/safe-to-restart.sh lists what is still running). CI gds #5 for ee69fc8: runs/ci_gds5.done.
- LibreLane's pinned OpenROAD 26.4 installed (owner-approved) in tools/tt-venv: full local
  hardening now works (harden-local.sh version check fixed). Local build of main FAILED at step 38
  (DPL negotiation legalizer did not converge, 256 violations after ~3,600 hold buffers; the
  PSM-0069 lines are expected before ExtendPowerStripes, CI #4 has them too). Z's branch passed
  that step (luck-dependent). Owner wants the uncertainty REMOVED: agent P2 (worktree
  agent-a2e21667a12ee504e) finds a robust same-feature fix (padding/density/legalizer/latch RF).
  Z's branch full build: Z worktree runs/harden_ext.done.
- P2 (WIP a54c9b3, worktree agent-a2e21667a12ee504e): failure reproduces exactly (step 38 only:
  scripts/pe/dpl/run.sh). Cause: hold repair adds 3,574 dlygate4sd3_1 (58k um^2) into areas that
  global placement already packed to 85.6% (auto density 60->68% + routability mode); 609 bins
  >100% (worst 159%) above IMEM and right of DMEM. Legalizer is borderline on EVERY netlist (CI #4
  passed only via fallback; ext branch after 110 rounds) -> CI #5 passing would be luck too.
  Next (P2's list): placement-only tests on pre_dpl.odb (scratchpad; recreate with run.sh),
  then flow runs with GPL_CELL_PADDING=2 (lead), routability off, MT_RF_LATCH; robustness on 3
  perturbed netlists; one full hardening; commit config. Owner's 0.15/0.05 unchanged.
- Merged this session: T2 port gap tests (06fb347; mt_port kill 83.4 -> 92.5%, 98.9% excl.
  equivalent), F FPGA build (6ff4dda; 60/50 MHz timing met with build.tcl directives), L harden
  script fixes, bit-order rule (b78705f, owner: CFG[15] must not change mid-transfer).
- FPGA (agent F, worktree agent-a396a92baa7558e2a): all Boolean pins verified from the official
  schematic/manual (tools/boolean-board/); chip on Pmod A + Pmod C (B pins disputed between docs);
  50 MHz bitstream building; 60 MHz pending. Owner asked for an adjacent A+B option + a pin-finder
  bitstream + one-Pmod grouping for the logic analyzer (in progress).
- I2C: 400 kHz preset violates tVD;DAT with realistic pull-ups (sda_delay 50 cycles); agent I
  (worktree agent-af28580cdbb7c3031) fixing presets + RC-aware test. Analog check: openvaf-r
  installed (tools/bin, from fides.fe.uni-lj.si, sha256 bd4854a6...), PDK models compiled;
  agent N2 (worktree agent-a68b2f7e28a2edafe) running ngspice I2C rise/fall/VOL.
- I2C presets (agent I, WIP 3fbb6a3, NOT merged): with a modelled RC rise (RC 300 ns @400k, 1 us
  @100k) the OLD presets violated tVD;DAT, tHIGH (both speeds), tSU;STA/tBUF (100k); STOP readback
  too early. NEW presets: 400k -> P=164 (366 kHz), 100k -> P=640 (93.75 kHz), sda_delay 28/105;
  repeated-START and STOP readback fixed; test_i2c.py checks all 8 rules at RC 0 and at budget.
  Verilator i2c_sim/400k/100k + all_four pass. MERGED 5df4287: Icarus + Verilator I2C suites, all_four, 722 model tests all pass.
- ANALOG I2C (N2, ngspice + PDK models; results in its worktree verif/analog/results/summary.md,
  rerun: scripts/detach.sh analog_i2c python3 verif/analog/run.py):
  - VOL at 3 mA: 4 mA pad 0.94 V (FAILS 0.4 V), 16 mA pad 0.17 V, 30 mA pad 0.087 V. Which pad
    TT-IHP uses for uio decides the recommended pull-up; with 2.2k the 4 mA pad gives ~0.31 V.
  - 400 kHz preset ALSO fails tHIGH (high phase only 50 cycles = 0.83 us -> needs RC <~ 190 ns),
    besides tVD;DAT. Agent I (fixing presets) must cover both.
- FPGA (F, WIP 68bddc6, not yet rebuilt): pin maps split (pins_ac.xdc default verified; pins_ab_*
  candidates); first Pmod carries uo_out[0..3]+uio[0..3] (covers most demos). Pending: pin-finder
  bitstream, rebuilds, README. 50 MHz bitstream from the older map exists (rebuild needed).
- Owner rules added: failed downloads -> report URL + folder to the owner.

## Session 12b (2026-12-14, 11:10) (history)

- Agents (F, T2, Z) hit the usage limit (resets 15:30); resume them then. CI gds for ee69fc8
  still running: runs/ci_gds5.done (detached watcher).
- Merged: coverage + mutation (0804c98; kill rates after new tests alu 95.0, core 92.0, decode
  95.5, pinmux 93.5, port 83.4%; expression coverage 99.4%), write-up refresh (8bef0c0),
  lint waiver (fec211a), scripts/detach.sh + ci-watch.sh + safe-to-restart.sh (owner rules).
- Gate-level on main's netlist: 9/10 suites PASS (system, uart_hello, spi, all_four, i2c sim/
  400k/100k, uart_rx, tt_top; uart_tx earlier); proto_uart_echo still running
  (.claude/worktrees/agent-accbaa78ad17f9f2b/synth/out/gl_new2.log).
- Z external clock wiring: +19% wirelength, Metal3 57% -> 72% (overflow 0). Diagnostics: control
  (main + 8 unused flops) 3.09M = main, so NOT placement noise; fixed clock pin instead of the
  20:1 select still 3.66M, so NOT the clock-pin select. Cause is elsewhere in the ext-clock logic
  (shifter/counter/FIFO path muxing). Variants e2 (clock pin limited to pins 7-19, feature-
  reducing, owner decides) and e3 (clock = another port's in-pin select) running detached in Z's
  worktree runs/route_e2.done, route_e3.done. Next for Z: localise which part adds the wiring.
- F: Vivado check-mode builds at 60/50 MHz exited 1 (pins-not-verified gate), exploratory exp_60/
  exp_50 exited 0; F to analyse in fpga/build/ of its worktree and finish the pin check.
## FPGA agent (2026-12-15) — pins verified, pin maps, pin finder, bitstreams

- All Boolean pins verified (owner-approved downloads of the schematic Rev V2.1, the reference
  manual and its Figure 7; URLs + SHA-256 in fpga/boolean.xdc and fpga/README.md). UART: V12 =
  FPGA input (FT2232H BDBUS0 = TXD), U11 = output. BTN0 reads 1 when pressed (manual).
- Pin maps (fpga/pins_*.xdc, chosen by build.tcl): default A+C (verified, both documents
  agree); A+B with Pmod B per schematic (`pmodb=sch`) or per manual (`pmodb=man`), NOT verified
  (the documents disagree on Pmod B pins 3/4/7/8). Grouping: Pmod A = uo_out[0..3] + uio[0..3]
  (all_four, UART, I2C, PS/2, SPI flash, DMX, sniff on one analyzer connector); 2nd Pmod =
  uo_out[4..6], ui_in[3], uio[4..7]. Wrapper ports renamed uo_pin / ui3_pin / uio_pin.
- Pin finder (fpga/pinfind/, 4-test cocotb bench in run-tests.sh): every Pmod B candidate ball
  sends its name as 9600-baud UART; a jumper from a Pmod B pin to Pmod A pin 1 lights the LED of
  its ball. Bitstream fpga/out/pinfind/pinfind.bit built (timing met).
- Builds 2026-12-14/15, default A+C map, BOTH bitstreams written: 60 MHz WNS +0.038 ns, WHS
  +0.036 ns (2nd placement strategy; the 1st missed by 0.97 ns, so build.tcl now tries up to 5
  placement strategies), 5,801 LUTs / 3,589 FFs / 3 BRAM / 0 DSP; 50 MHz WNS +0.717 ns, WHS
  +0.033 ns. 60 MHz A+B sch/man check builds met (+0.007 ns). Pin finder bitstream met.
- Netlist check (Vivado netlist + unisims): ALL suites PASS on the 60 MHz netlist (system 12,
  proto_spi 8, uart echo 10 / hello 8 / tx 2 / rx 1, i2c 2, all_four 5, tt_top, wrapper 5).
- NEXT (owner, when the board arrives): fpga/README.md section 2 (program) and, for Pmods A+B,
  section 4 (pin finder) first.

## FPGA agent (2026-12-14) — Vivado build + Boolean pin check

- Pins checked against Real Digital's official Boolean constraints file (realdigital.org
  downloads/8d5c167add28c014173edcf51db78bb9.txt, SHA-256 4ad1c2f9...a6d3; copy in
  tools/boolean-board/Boolean.xdc, git-ignored). Clock F14, BTN0 J2, SW0-3, LD0-15 and UART
  (V12 rxd, U11 txd) match, all LVCMOS33. The file has NO Pmod pins: our 16 Pmod guesses were
  7-segment pins (11) or not package pins at all (5) and are removed (`PACKAGE_PIN TODO`).
  `## PINS_NOT_VERIFIED` stays, so no bitstream yet. Only the Upgrade board has the Pmod+
  connectors. NEXT (owner): approve downloading the Boolean reference manual/schematic (or
  read it yourself) to fill the 16 Pmod pins, UART direction and BTN0 polarity
  (fpga/README.md section 0).
- Vivado 2026.2 runs (build.tcl `check` mode = no bitstream): default flow failed timing
  (60 MHz WNS -4.768 ns, 50 MHz -1.839 ns; all failing paths start at timed-port CFG registers:
  pin-mux claim chain -> uo_out read-back -> port input select -> start/event time, 41 levels).
  Fixed FPGA-side only: synthesis -retiming + PerformanceOptimized, Explore/ExtraTimingOpt/
  AggressiveExplore directives. Now 60 MHz WNS +0.003 ns / WHS +0.026 ns, 50 MHz +0.371 /
  +0.049 ns, TNS 0. Utilization 60 MHz: 5,820 LUTs (17.9%), 3,588 FFs, 3 BRAM tiles, 0 DSP.
- `u_chip` has keep_hierarchy; build.tcl writes chip_funcsim.v; new fpga/sim/netlist-test.sh
  runs the wrapper bench + full-chip suites on the Vivado netlist with unisims.
- timing.xdc: dropped the LOCKED false path (no valid startpoint, Vivado critical warning).
- Netlist check (Vivado netlist + unisims, Icarus) at stop: 60 MHz tt_top 1/1, system 12/12,
  proto_uart_rx 1/1 PASS; 50 MHz tt_top PASS; wrapper bench + other protocol/i2c/all_four
  suites still running detached in the FPGA agent worktree (runs/INDEX.txt there:
  net60_rest, net60_all (its fpga_wrapper), net50_quick2), 0 failures so far. NEXT: read those
  .done/.log files; then merge this branch.

## Session 12 (2026-12-14 morning) (history)

- Write-up + datasheet updated (WRITEUP.md, info.md): 10 protocols with code sizes (.text at
  9eb4f7b), port upgrades, Icarus+Verilator, EQY + gate level, routing story (Metal4 root cause,
  config-only fix, latch reserve), AI section; Z and mutation round 2 marked preliminary. TODO
  list in the write-up appendix (CI result for ee69fc8 first).
- ROUTING FIX MERGED AND PUSHED (owner pre-approved push): ee69fc8 pushed to origin/main.
  Fix = config only: RT_MIN_LAYER Metal1 (clocks Metal2+) + Metal4 ROUTING_OBSTRUCTIONS over both
  SRAMs. Latch register file option merged but OFF (reserve). Verilator regression on ee69fc8:
  all suites pass. CI gds run for ee69fc8 being watched read-only; if it fails, ask the owner
  to download its log archive.
- PC rebooted again overnight: gate-level runs got only proto_uart_tx (PASS); Z's jobC/jobF and
  F's Vivado runs died. Relaunch them.

## Session 11 end (2026-12-14) (history)

- Agents stopped; detached runs left going (they save results by themselves). NEXT SESSION FIRST,
  read these results:
  - Regression of main edd09d4 (Verilator): runs/regress_edd09d4.log ("All suites passed." or a
    FAIL line).
  - Gate-level suites: .claude/worktrees/agent-accbaa78ad17f9f2b/synth/out/gl_new.log.
  - Z: .claude/worktrees/agent-a33f4ade4c908f1b0/runs/jobC.done (formal prove/cover) and
    jobF.done (GPU fuzz + new selected_port_seeds.txt + lockstep).
  - V, H, F: see each agent's handoff and its worktree (V runs/, H mutation/, F fpga/build/).
- Then resume V (routing fix -> verify -> pre-approved push), F (FPGA build), H.

## Agent V routing fix (2026-12-14) — branch worktree-agent-ae5b5a009941f0da6

- **Cause of the gds #4 timeout:** Metal3 is the only horizontal signal layer (Metal1 unused by the
  PDK default, TopMetal1 = TT power). It overflowed (CI GRT 90%, overflow 6,835); global routing
  then sent wires straight across the SRAMs, which block Metal1 and Metal3 completely, so detailed
  routing drew wrong-way Metal4 there and shorted with the SRAM power columns/stripes: the ~6,500
  violations that never cleared were Metal4 shorts inside the SRAM footprints.
- **Fix (src/config.json, editable part only, no RTL change):** RT_MIN_LAYER Metal1 (clocks stay
  Metal2-4 via RT_CLOCK_MIN_LAYER) + ROUTING_OBSTRUCTIONS Metal4 over both SRAMs. Local: GRT
  overflow 0 (M3 56%); detailed routing of the gds #4 placement 168k -> 548 violations in 13
  iterations, still falling (local 2022 OpenROAD is ~2x more pessimistic than CI's).
- Other options measured (scripts/pe/route-sweep-results.md): latch register file (mt_regfile
  USE_LATCH, define MT_RF_LATCH, off by default; test/run_regfile_latch.sh) and automatic clock
  gating (SYNTH_CLOCKGATE_*, lgcp_1 judged usable): -110k um^2 but not needed for routing; FIFO 2 /
  3 ports measured only (owner decides cuts). 2P SRAM stripe pairing bug fixed in odb_stripes.py.
- Verified on this branch: full regression SIM=verilator and icarus (all suites), make -C formal
  (12/12), riscv-formal rvfi (44/44), regfile_equiv, regfile_latch. Still running detached:
  runs/drt_chain.sh (detailed routing of current main's placement with Metal1; results in
  runs/psm/drt_mbase_m1/drt.log, grep "Number of violations") and runs/regress_final.sh.
- **Next:** merge this branch to main, then the owner-approved push and CI gds run; watch CI's
  detailed-routing violation count (should fall to 0 well before iteration 64).

## Session 11 (2026-12-14, night) (history)

- PC rebooted twice more (15:56 and ~00:30); detached runs died each time. Keep re-launching.
- Vivado 2026.2 installed by the owner at /home/aryan/2026.2/Vivado (on PATH). Owner approved
  downloading Real Digital's official Boolean Board XDC (read-only, into tools/boolean-board/).
  Agent F (new) verifies pins, runs fpga/build.tcl at 60 and 50 MHz, reports real numbers.
- Merged: S's gate-level flow + EQY (2214089; scripts/gl-test.sh, scripts/eqy.sh; EQY 877/928
  proved, 51 explained-but-unproven cut-point mismatches). Gate-level suites on main's netlist
  relaunched detached: log .claude/worktrees/agent-accbaa78ad17f9f2b/synth/out/gl_new.log
  (one PASS/FAIL line per suite; per-suite logs test/sim_build/logs/gl_<suite>.log there).
  Agent S itself cannot be resumed (stopped); its work is complete apart from these runs.
- Resumed: V (routing fix, priority), H, X, Z (all nice 19).
- Merged X: PS/2, NEC IR, DMX512 all pass on Icarus (edd09d4). 10 protocols now tested.
  Regression of that merge running detached: runs/regress_edd09d4.log.
- Z (28ee3e4, NOT merged): SPI target modes 0-3 + I2C target 3 speeds PASS on full chip (Verilator
  and Icarus, sigrok-checked). Detached in Z's worktree: runs/jobC.done (formal prove+cover),
  runs/jobF.done (GPU fuzz 100k + new selected_port_seeds.txt + lockstep). Commit the seeds when
  "0 disagree" + lockstep pass; merge after V's routing decision (slow corner -0.25 ns).

## Session 10 end (2026-12-13, afternoon) (history)

- V ran (whole machine) on: sweep on current main, detailed-routing check for the Metal4
  violations, then applying the latch + clock-gate fix + full regression/formal. Others (H, S, X,
  Z) ran at nice 19. At the end, agents were told to keep long compute runs going DETACHED
  (setsid nohup, results/logs in their worktrees) so they finish while the PC stays on without
  Claude. NEXT SESSION FIRST: check each agent's handoff for the detached runs and read their
  result files/logs in .claude/worktrees/agent-*/ (V: runs/, H: mutation/, S: synth/out/,
  X: test/sim_build/logs/, Z: runs/), then resume V (apply fix -> verify -> pre-approved push).
- Z (690cec9, NOT merged): external clock built end to end (CFG[21] EXTCLK, CFG[22] FRAME,
  stretching; SPI target 324 B, I2C target 860 B C demos). Model 758 pass, RTL lockstep 42/42.
  Area +766 um^2 synth (+0.14%), but slow-corner setup -0.25 ns worse: check against V's budget.
  Detached runs at stop: formal (runs/jobA.done) and full-chip targets tests (runs/jobB.done) in
  Z's worktree; then reselect port seeds with the GPU fuzz. Merge only after the routing decision.
- New owner rule (CLAUDE.md): never cut features without a wide-scope same-feature optimisation
  study and the owner's decision.

## Session 9 end (2026-12-13, early morning) (history)

- **Owner pre-approved ONE push** (2026-12-13): "push it when done" = push main to origin once
  agent V's routing fix is applied AND passes full regression + formal + local routing check +
  the blocking attribution check; then watch that CI run read-only and report. Any other GitHub
  action still needs fresh permission.
- Regression on main 3ce9470: ALL suites PASS (SIM=verilator, 50 random + 50 random-port seeds).
- Vivado will be installed on THIS machine (CLAUDE.md updated).
- Agents resumed this session with fixed budgets (V 9, H 4, S 3, X 2, Z 2) and stopped again at
  the end; each has WIP committed on its branch — see their entries below and their branches.
  Resume order: V (routing fix, then the pre-approved push), then H, S, X, Z.
- V at stop (ee3c1d2): lgcp_1 clock-gate cell judged USABLE (excluded only by copied upstream
  defaults; no documented defect; precheck DRC/LVS would catch layout issues). On current main:
  base synth 553k um^2, M3 90.5%; latch+clock-gate 442k (routing not yet run); start-on-event
  adders cost ~6k um^2. Metal4 violations still not located: the detailed-routing check needs a
  QUIET machine (~30-40 min/pass at 4 threads). NEXT SESSION: run V ALONE first (pause other
  agents) for steps 1-3 in its report (sweep7, drt + drc_summary, apply config + full
  regression/formal), then the pre-approved push.
- X at stop (1c4bc7a): all six PS/2 / DMX512 / NEC suites have passed at least once; NEC
  real-time passes on Verilator (7.35 M cycles, 75 s) — one Icarus confirmation run left (an
  earlier Icarus run hung; cause unknown, possibly test-side). Then merge X's branch.
- Z at stop (0a1e077): Plan 3 T3 external clock designed (CFG[21] EXTCLK, CFG[22] FRAME for I2C
  START/STOP -> STATUS[11]/[12], clock stretching; SPI target up to ~5 MHz at 60 MHz); Python
  ISS + 19 unit tests pass. Not started: GPU ISS, RTL (~7 flops + 20:1 mux per port), formal,
  C demos, area. Main baseline for comparison: synth 553,337 um^2, calibrated 67.5%.
- S at stop (633dc34): re-synthesized current main (553,337 um^2); EQY PDR fallback added
  (untested); gate-level suites on the new netlist not yet run.
- H at stop (ce289a9): new tests already kill a mutant the old suite missed (mt_core #58 via
  test_debug_threads); mt_port mutation must restart (RTL changed); ~1-3 h of runs left.
## PS/2, NEC IR, DMX512 drivers (agent, branch worktree-agent-ab51f90e161cc275b, 2026-12-12)

- C drivers sw/lib/ps2.c, nec_ir.c, dmx.c; examples ps2_keyboard.c, nec_remote.c, dmx_frames.c;
  models test/models/ps2_keyboard.py, nec_ir.py, dmx512_rx.py; tests test_ps2.py,
  test_nec_ir.py, test_dmx512.py (real timing at 60 MHz; suites added to run-tests.sh).
- Results (2026-12-13): Icarus PASS: ps2_12k5, ps2_limits (30 and 50 us), dmx512,
  nec_loop_scaled, nec_remote, nec_realtime (7.35 M cycles, 16-34 min; Verilator 75 s).
  nec_realtime and nec_loop_scaled re-confirmed on Icarus after the model fix (780dbae).
  Ready to merge (all suites listed in scripts/run-tests.sh).
- The earlier nec_realtime timeout (thread 0 still running at 8.1 M cycles) was a bench-model
  bug, not the chip: IrReceiverModule restarted its 1.5-carrier-period hold timer on ANY change
  of uo_out, and the SPI debug port's MISO (uo_out[7]) toggles while the test polls status. The
  old test began polling just before the repeat code's last burst ended, so the demodulated
  output never went high again and the chip (correctly) never saw the repeat code finish.
  Reproduced on Verilator (n_ev 1, demod output stuck low from 7,251,580); fixed with an
  absolute deadline moved only by carrier pulses (same conditions then: n_ev 2, done).
  The test also bounds the program's wait (max_wait 20 U) and logs the chip's events.
- NEC "done=0" was a harness bug, not RTL/ISS: DMEM reads over the SPI debug port return 0
  while any thread runs (documented mem_ok rule); the NEC receiver thread never ends, so the
  test now halts it (ld.halt()) before reading. Reproduced in 20k cycles, confirmed fixed.
- sigrok 0.5.3 decoder bugs worked around in the tests: ps2 (device-to-host only; eats the
  next frame's start edge), dmx512 (new BREAK only after 512 slots: per-packet slices),
  ir_nec (no extended addresses).
- Sizes (text): ps2_keyboard 1672 B, nec_remote 2176 B, dmx_frames 996 B.
- Port limitations seen: an armed START_AT holds back already-queued words (NEC TX polls the
  TX level before arming the next burst); no carrier gating (bursts are whole carrier periods,
  552.3 us for 562.5 us; starts stay cycle exact); no shifting on an external clock (PS/2 is
  bit-by-bit in C, fine at <= 16.7 kHz); WAIT does not sample a data pin at the event (PS/2
  reads GPIO after it; fine because DATA is stable >= 30 us); one pending OUT_AT per port
  (dmx_send blocks through the BREAK); WAIT timeouts count in PERIOD units.

## Session 8 end (2026-12-13, night) (history)

- Blocker unchanged: routing congestion. Resume agent V FIRST (worktree
  agent-ae5b5a009941f0da6): it must merge main (now incl. port upgrades) and recommend a variant
  measured on it; then CI chip build with owner permission.
- Merged this session: WS2812 + 1-Wire (57f8587), Plan 3 Task 1 port upgrades (9c81544:
  start-on-event WAIT, STATUS[10], GPIO set/clear at 0x2000_0110..011C, OUT_AT wrap fix; UART
  RX back-to-back down to P=22; +8,965 um^2 synth, estimate 68.4%). Regression after that merge
  was stopped at 9 suites, all PASS: re-run the full regression first thing.
- Agents with WIP to resume: V routing; H mutation round 2 + coverage (new illegal/thread/pin/
  debug tests pass); S gate-level + EQY; X PS/2 (12.5k passes), NEC (done=0 was a harness bug:
  debug port reads DMEM only when threads are halted), DMX512 — at stop (9dcb5e9): PS/2 all 3
  PASS, DMX512 PASS, NEC ÷16 loopback PASS; NEC remote-to-chip needs one re-run after a sigrok
  tolerance fix; NEC real-time FAILS (thread 0 still running at 8.1 M cycles; debug per X's
  next steps); Y Verilator
  for all cocotb benches (speed-up, second simulator); Z Plan 3 Task 3 target roles (external
  clock; RTL not to be merged before V's routing budget is known).
- S at stop (1811633): gate-level on the pre-merge netlist: tt_top, system 12/12, uart_rx,
  uart_hello 8/8, i2c_400k, i2c_sim 2/2 PASS; others partial (stopped, not failed). EQY runs to
  completion: 869/920 proved, 51 unproven (believed naming/cut-point mismatches: start_pc,
  sh_tx, spi_miso, SRAM enables) — not yet a pass. Next: re-synth on current main, re-run.
- Merged Verilator support (14244cc): SIM=icarus|verilator|both in scripts/run-tests.sh
  (default icarus; owner decides). All 32 suites pass on Verilator (370 s total, 2 jobs);
  full-chip suites 3-6x faster. Verilator has no X/Z, so Icarus stays the reference for X checks.
- V at stop (f0d03dc, table in scripts/pe/route-sweep-results.md on its branch): local router
  calibrated vs CI (M3 92.0% vs 90.2%). Best keep-all-features candidate: LATCH register file
  (MT_RF_LATCH) + auto clock gating (SYNTH_CLOCKGATE_MIN_WIDTH 8): M3 77.5%, overflow 1,455
  (from 6,228); synth 541k -> 434k um^2. KEY NEW FINDING: CI's stuck detailed-routing violations
  are on METAL4 (5,434 shorts), not M3 — suspects: SRAM macro areas + extra power stripes; not yet
  located. Open: lgcp_1 clock-gate cell is on the PDK dont-use list (check why); measure on
  current main incl. start-on-event adders; detailed-route check. 2P SRAM power-stripe pairing
  bug fixed (989e426), may explain gds #1 PSM-0069 (unproven).
- Owner: Vivado will be installed on THIS machine (owner, 2026-12-13; under the home folder,
  Spartan-7 only). Then: run fpga/build.tcl for real timing/utilization (60 and 50 MHz) and
  verify fpga/boolean.xdc pins against the official Boolean Board XDC (download needs owner OK).
  FPGA board and logic analyzer arrive later.
## Verilator for the cocotb benches (2026-12-12, late; WIP)

- Every cocotb bench (test/ and fpga/sim) builds and passes under `SIM=verilator`
  (`--no-timing`, `-DNO_WAVES`, waivers in `test/verilator.vlt`, builds in `sim_build/vl_*`).
  `SIM=verilator|both scripts/run-tests.sh` (default stays icarus). Full suite on Verilator,
  JOBS=2: all 32 suites pass, same test counts, 370 s wall.
- Bench fixes: `test/models/pins.py` remembers a 'z' a model wrote (2-state sim), and
  `test_models.py` no longer changes SCK with MOSI/CS# in one time step (Icarus and Verilator
  order same-step writes differently). Both pass on both simulators.
- Speed-up so far (wall s, JOBS=2, machine shared): system 17 -> 6, proto_spi 73 -> 21,
  proto_uart_echo 139 -> 28, proto_uart_hello 38 -> 11, proto_uart_tx 104 -> 17,
  proto_uart_rx 18 -> 5, i2c_sim 49 -> 14, i2c_400k 29 -> 10. Short unit benches ~1x.
- Next: finish the Icarus reference run (`SIM=icarus scripts/run-tests.sh 2`) for the rest
  of the table (i2c_100k, all_four, jtag, swd, sniff, fpga_*, random_*), then
  `SIM=both scripts/run-tests.sh` once; owner decides whether Verilator becomes the default.

## Session 7 end (2026-12-12, evening) (history)

- Same blocker: routing congestion (see the session 6 block). Agent V (worktree
  agent-ae5b5a009941f0da6) has a routing estimator + latch register file option (WIP); resume it
  FIRST. Its preliminary synth numbers: latch regfile -87k um^2; latch + FIFO 2 + 3 ports -186k.
  Then: CI chip build of its recommendation (push only with owner permission).
- Merged this session: write-up + datasheet update (78d7ab9: JTAG/SWD, sniffer, arch tests,
  verification numbers, routing story, port limitations; TODO list in the write-up appendix).
- Agents with WIP branches to resume (SendMessage by agent id, or re-launch with the branch):
  V routing fix; P port upgrades (Plan 3 T1); H mutation/coverage + new gap tests; R1 1-Wire
  re-run then merge WS2812/1-Wire; S gate-level suites + EQY; X PS/2, NEC IR, DMX512 (new).
- After V: Plan 3 T3 (SPI/I2C target roles) needs P merged first.
- Session 8 (2026-12-12 night): agents resumed with FIXED job budgets (V 8, H 5, S 4, X 3, P 2,
  R1 1) because independent jobs.sh sizing overloaded the machine (load 30-46). Interim: 1-Wire
  full chip passes (sigrok link+network); H added illegal-encoding, thread-restart, pin-conflict
  and 4-thread debug tests (all pass, no bugs); X has PS/2, NEC IR, DMX512 drivers, one open
  issue: NEC ÷16 loopback, ISS completes but chip leaves done=0 (investigating; possible real
  mismatch).

## Session 6 end (2026-12-12, midday) (history)

- **Blocker: routing congestion.** CI gds #4 (bc69a42) placed fine (area fix worked) but timed
  out at 6 h in detailed routing. Global routing: Metal3 90.2% (overflow 6835), Metal2 83.1%,
  Metal4 37.0%, total overflow 8210; detailed routing stuck at ~6,500-8,000 violations. Only
  Metal2-4 carry signals. Owner-downloaded CI log saved at ci-logs/gds4_3_gds.txt (git-ignored;
  GRT report near line 37856). The local LibreLane run (runs/) died early with an STA error
  (local env issue at step 12, not a design problem); not needed.
- **Agent V (critical path, worktree .claude/worktrees/agent-ae5b5a009941f0da6):** local flow
  through global routing + fix sweep: density/padding, macro placement, 3 ports, FIFO 2,
  register file in 2P SRAM (fix the gds #1 PSM-0069 power check), and a LATCH-BASED register file
  with clock gating (owner idea; Ibex-style sg13g2 latches + ICG cells; TSPC/HLFF custom cells
  rejected: not in the std-cell library, and the problem is wiring, not flop type). Resume V
  first; then CI check of its recommendation (push only with owner permission).
- **Merged today:** JTAG + SWD (C drivers, sigrok-checked), sniffer mode (Plan 3 Task 2, CFG[30],
  ~0 area), riscv-arch-test RV32E 39/39 on ISS + RTL (QEMU reference signatures;
  scripts/arch-test.sh), demo-board loader. Full regression passed after the sniffer merge.
- **Agent results so far (WIP branches):** H: line coverage 99.6%, toggle 88.2%, expression
  94.6%; mutation kill rates alu 93.5%, decode 87.9%, pinmux 88.9%, core 84.4%, port (pre-sniffer)
  89.9%; top gaps: illegal encodings, debug port on threads 1-3, pin conflicts. R1: WS2812 done
  (sigrok-checked); 1-Wire full-chip test needs one re-run (test bug fixed). S: gate-level flow
  scripts/gl-test.sh works (system 12/12, uart suites pass on gates; register file has no reset,
  harness zeroes it); EQY nearly working. V: routing estimator + latch regfile option (WIP).
- **Still in worktrees (WIP, resume with SendMessage or re-launch):** P port upgrades (Plan 3
  T1; must merge main incl. sniffer, re-check area), H coverage+mutation, R1 WS2812 + 1-Wire,
  S gate-level flow.
- **Resources (owner):** no desktop reserve any more; scripts/jobs.sh keeps 1 core + 1 GB.
  Spare capacity only for necessary work.
- **Owner to-do:** team names; confirm WRITEUP.md section 9; verify fpga/boolean.xdc pins.

## Session 5-6 update (2026-12-12) (history), then the session 4 block below

- **Area fix (owner's choice)** in src/config.json: SYNTH_STRATEGY "AREA 2", clock uncertainty
  0.15, hold margin 0.05. Local estimate 66.4% (was 90.9%). Pushed to GitHub (bc69a42, owner
  approved). CI: test + docs passed; **gds #4 was cancelled at GitHub's 6-hour limit in
  "Build GDS"** (earlier builds took ~40 min). Investigating with a local run
  (scripts/harden-local.sh -> runs/harden.log) to find the slow step. Next push needs permission.
- **Merged this session:** four-protocols demo (Task 8), port/pinmux formal (Task 9, 11/11
  injected bugs caught; formal Makefile runs _prove after _bmc), Boolean Board FPGA build
  (fpga/, pins all VERIFY — owner checks against the board manual), K's estimator
  (scripts/place-estimate.sh, scripts/pe/), write-up draft docs/writeup/WRITEUP.md + datasheet
  docs/info.md, LTO + mem.c (all_four 3372 B of 4096), demo-board loader (tools/mtload/rp2350,
  VERIFY list in tools/mtload/README.md).
- **Plan 3 approved** (docs/superpowers/plans/2026-12-11-plan3-stretch-and-finish.md).
- **Agents in progress (worktrees .claude/worktrees/agent-*):** P port upgrades (Plan 3 T1),
  Q sniffer mode (T2), H coverage+mutation, R1 WS2812+1-Wire, R2 JTAG+SWD, S gate-level flow,
  U riscv-arch-test (owner approved cloning riscv-non-isa/riscv-arch-test into tools/).
  Merge each after: no attribution lines, regression passes, area re-measured for RTL changes
  (P and Q both touch mt_port.v: merge one at a time).
- **Owner to-do:** team names (write-up + info.yaml); confirm WRITEUP.md section 9 (AI use);
  verify fpga/boolean.xdc pins; later demo board VERIFY list.

## Current state (2026-12-11, end of session 4) (history)

**Start of next session:** ask the owner for (1) permission to push main (many commits ahead;
owner said: push only after the area fix) and (2) read-only CI access (public REST API via curl;
owner downloads GDS_logs zips from the browser). Every GitHub action needs explicit permission.

**Progress ~55%.** Plan 1 done except a passing chip build. Plan 2 ~85%: timed ports (RTL/ISS/C
API), CRC, pin mux, UART/SPI(4 modes)/I2C(100k/400k) drivers on the full chip, checked by device
models + sigrok; random lockstep (core + ports, thousands of programs) all pass; independent GPU
ISS incl. ports agrees with the Python ISS (10k port programs); riscv-formal 44/44 + property
proofs pass. Remaining Plan 2: area fix (blocker), four-protocols-at-once demo, finish port
formal (E) and mutation (H). Plan 3 not started: Boolean Board FPGA, stretch protocols, write-up.

**Blocker — area:** CI gds #3 failed placement at 90.9% utilization (target ~70%). From agent K:
LibreLane SYNTH_STRATEGY "DELAY 4" adds ~94k um^2 of buffers (try AREA strategies); hold buffers
~94k (0.25 ns clock uncertainty + 0.1 hold margin; most paths miss hold by ~0.035 ns); one tie-hi
cell per flop ~38k (flops without reset map to dfrbpq with reset tied high). Other levers: FIFO
depth 4 -> 2 (-40k synth), 50 MHz, 2P SRAM register file (-89k; its CI power failure may be
2P-specific). Next: take K's measured table, apply the smallest set of config/RTL changes, rerun
locally (scripts/place-estimate.sh), then ask to push and rerun gds.

**Unfinished agent branches (git worktrees in .claude/worktrees/; review: no attribution
lines, tests pass, then merge):**
- worktree-agent-a0fb72afaae41f93c — K: scripts/place-estimate.sh + option sweep (area).
- worktree-agent-a03027ef0e50f9236 — E: port/pinmux formal (pinmux done; port prove passed).
- worktree-agent-a822426bb26536412 — H: coverage (96.7% line) + mcy mutation campaign.
All other agent branches are merged; their worktrees can be removed (git worktree remove).

**Done 2026-12-11 (session 5):** four-protocols-at-once demo merged (sw/examples/all_four.c,
test/test_all_four.py: each protocol's pins identical alone vs together; IMEM 3960/4096 B —
adding memset/memcpy to the runtime would enable -flto, ~700 B saved; GPIO has no set/clear
aliases, so the demo gives each GPIO register one owner thread). FPGA build for the Boolean
Board merged (fpga/: wrapper, MMCM 60/50 MHz, block-RAM SRAM, UART->SPI bridge, build.tcl,
README; tools/mtload FpgaUartBackend; all simulated, ~20% LUTs of XC7S50). OWNER: verify every
pin in fpga/boolean.xdc against the Boolean Board manual (all marked VERIFY), then run
fpga/build.tcl in Vivado on the laptop; pip install pyserial pyelftools there.

**Rules decided (in ports.py docstring + Plan 2):** PERIOD/WIDTH must not change during a
transfer; PERIOD must not change while a timed WAIT is armed. Pads are registered (pins change
1 cycle after internal time). Candidate port improvements (not done): WAIT "start on event"
(UART RX), STATUS "WAIT armed", I2C clock-stretch follow, START_AT per FIFO word, clock duty.

**Facts:** die 1724.16 x 710.64 um, pins top edge x 30..191 um; IMEM/DMEM 2 x 1P_1024x32
(23% of die); register file flops (USE_SRAM=0); IMEM nearly full (i2c_eeprom.c 3.5 KB of 4 KB);
slow-corner timing ~-2 ns at 60 MHz pre-layout, typ fine. Owner wants spare CPU/GPU/RAM used
(scripts/jobs.sh sizes jobs, keeps 4 cores + 3 GB free) and wants the GPU used to cut CPU load.

## Log

### 2026-12-14 — mt_port mutation gaps closed (agent, branch worktree-agent-a71459270c0a5a207)
- test/test_core_ports_gaps.py (tb_core lockstep, every pad every cycle; run-tests.sh suite
  `ports_gaps`, ~50 s Icarus / ~12 s Verilator): NOW near 2^31 / the wrap / bit patterns, PERIOD
  up to 0xFFFF, WAIT timeouts up to 65535 periods, every WIDTH both bit orders, CFG writes in
  the start cycle, SNIFF in an edge cycle, LATE sweep, clamps/readback.
- Mutation round 3 for mt_port (KILL_SET=3, UPGRADE_FROM round 2): kill rate 83.4% -> 92.5%,
  excl. equivalent 89.2% -> 98.9%; 2 left (#27 #125, equivalent under the WIDTH contract).
- OPEN for the owner: changing LSB_FIRST mid-transfer makes RTL and ISS differ (reproducer
  in the test file, PORT_GAPS_KNOWN_DIFF=1). Document as undefined or change RTL/ISS.

### 2026-12-13 — external clock: SPI and I2C target roles (Plan 3, Task 3) — RTL NOT MERGED
- Branch worktree-agent-a33f4ade4c908f1b0. RTL waits for the routing budget (owner/V decide).
- Rules (model/metronome/ports.py docstring, Plan 2 pinned table, docs/info.md): CFG[21]
  EXTCLK shifts on edges of the CFG[14:10] pin (sample edge to !(CPOL^CPHA), drive edge after
  the sample shows the next bit), CFG[22] FRAME (in-pin change with the clock high now and
  last cycle -> STATUS[11] START / [12] STOP, W1C, aborts the word), clock stretching with
  CLK_OUT + open drain (hold after a drive edge with no word; release PERIOD/2 + 1 cycles after
  the next word's first bit). Pad edge -> data pad change in (3, 4] cycles; SPI half period
  >= 4 cycles + controller set-up (6 recommended, 5 MHz SCK).
- Hardware: 5 flops/port (prev_ck, sampled, stretch, START, STOP) + 2 CFG bits + a 20:1
  clock-pin select; the phase counter, bit counter, shifter, FIFOs, CRC are shared (the timed
  phase counter also times the stretch release).
- Area (scripts/place-estimate.sh, AREA 2, UNCERTAINTY 0.15, HOLD_MARGIN 0.05, vs main 9c81544
  src): synth std-cell 553,337 -> 554,103 um^2 (+766, +0.14%); flops 5226 -> 5254 (+28);
  final movable 645,995 -> 645,803 (-192: flow noise; util 70.91% -> 70.89%, calibrated
  67.5% -> 67.0%); setup slow corner -0.005 -> -0.253 ns (typ 6.021 -> 5.891, hold met). A first
  version with a saturating stretch counter cost +7,100 um^2 synth (+8,887 final); reusing the
  timed phase counter removed it. Quick yosys mt_ports alone: 251,258 -> 253,042 (+1,784).
- Demos: sw/examples/spi_target.c (16-byte register file; write [a][d], read [0x80|a][dummy]
  [reply]; 324 B text), sw/examples/i2c_target.c (address 0x42, pointer writes, repeated-START
  and current-address reads, NACK for other addresses, stretching; 860 B text).
- Tests: model/tests/test_extclk.py (ISS rules, exact cycles, limits, stretch, framing),
  test_targets_iss.py (both C demos vs cycle-level controller models: test/models/
  spi_controller.py, i2c_controller.py with stretch support), GPU ISS (independent, ext:*
  coverage features, cross-check lanes), rgen_ports external-clock sessions (own random
  stream; a clock on one input pin until cycle 60000), RTL lockstep programs ext_* in
  test/test_core_ports.py (a stretch-release mutant is caught), formal (port.sby: spec model
  of the edges/sampled flag/flags/abort, stretch rise/hold/fall properties, covers), full chip
  test/test_targets.py (controller models + sigrok spi/i2c + open-drain + I2C timing).
- Routing (2026-12-14, after merging main's routing fix; scripts/route-estimate.sh with
  PE_RT_MIN=Metal1 PE_OBS_M4=1, logs in this worktree's runs/route_{main,branch}/summary.txt):
  main: GRT overflow 0, M1 61.6% M2 50.2% M3 56.7% M4 13.5%, WL 3.07 M, final movable 646,768,
  setup slow -0.032; branch: GRT overflow 0, M1 69.0% M2 57.4% M3 71.8% M4 23.3%, WL 3.68 M
  (+19.7%), final movable 647,563 (+795), setup slow -0.094. Routes, but noticeably more wire
  for +766 um^2 of logic (placement differs run to run; worth a second seed / CI check).
- Next: selected_port_seeds.txt must be reselected (rgen_ports changed: GPU fuzz
  `python model/gpu_port_fuzz.py`), then merge after the routing decision.

### 2026-12-13 — gate-level simulation and RTL-vs-netlist equivalence (Plan 3, Task 5 prep)
- `scripts/gl-test.sh [netlist.v] [suite ...]`: the full-chip cocotb suites (tt_top, system,
  proto_*, i2c_*, all_four) on a gate-level netlist, with the PDK's IHP cell and SRAM Verilog
  models (Icarus reads the PDK SRAM models fine; test/sram_model has identical copies). One
  build dir per suite, parallel, PASS/FAIL + runtime per suite. Gate-level Icarus is ~15x
  slower than RTL (proto_uart_echo alone ~35-50 min).
- Harness fix: the register file has no reset; RTL runs zero it from cocotb, the flat netlist
  has no array, so `system_util.zero_regs_gl` makes the chip zero it (x1..x15 = 0; ebreak on
  all threads, then reset). This was the root cause of the only two gate-level failures seen
  (`test_halt_step_read_regs`, `test_halt_during_wait`); not a netlist bug.
- Results on the local "AREA 2" synthesis (before the mt_port change): tt_top 1/1, system
  12/12, proto_uart_rx 1/1, proto_uart_hello 8/8, i2c_400k 1/1, i2c_sim 2/2 all PASS; the
  long suites passed every test that ran before runs were interrupted. Full rerun on main's
  netlist (`synth/out/gl_area2_new`, 36,014 cells, 553,337 um^2): see below / its log
  `synth/out/gl_new.log` (git-ignored).
- `scripts/eqy.sh <netlist.v>`: EQY equivalence, RTL vs netlist (cells from Liberty, SRAMs as
  black boxes, matched on flop/SRAM outputs and ports, RTL side runs `fsm` because synthesis
  re-encodes fetch_state one-hot). On main's netlist: 877 of 928 partitions proved in 7.5 min;
  the 51 unproven are cut-point artifacts explained in the script header (40 start_pc: two
  unnamed copies of mmio_addr[3:2] that synthesis made for the START_PC read port; 4 SRAM
  enables: the RTL `en` net no longer exists; 7 flops that drive output ports through a
  buffer). A PDR fallback was tried: it only shows the start-state counterexample of those
  unnamed copies, so it was dropped.
- Next: on the CI netlist (`final/nl/*.nl.v`) once gds is green, run both scripts; optionally
  close the 51 with name-mapping rules for EQY.

### 2026-12-12 — WS2812 and 1-Wire drivers (Plan 3 stretch protocols, existing port hardware)
- `sw/lib/ws2812.c` + `include/ws2812.h`, example `sw/examples/ws2812_chain.c` (up to 16
  LEDs on uo_out[4], port 0). Each data bit = 3 port sub-bits of 25 cycles (1 -> 110,
  0 -> 100, MSB first), one colour byte per 24-bit word: T0H 0.417 us, T1H 0.833 us, bit
  1.250 us at 60 MHz, frames back to back with no gap, 80 us low reset between frames,
  START_AT for an exact frame start. Underrun (FIFO ran dry) is detected by checking the port
  is idle at the frame's exact end cycle. Size: ws2812_chain.elf 780 B text.
- `sw/lib/onewire.c` + `include/onewire.h`, example `sw/examples/onewire_ds18b20.c` (uio[5],
  open-drain, port 0): slot = 14 sub-bits of 5 us (write-1/read: 5 us low, write-0: 65 us
  low, slot 70 us; read sampled at 12.5 us); reset by two OUT_ATs (500 us low), presence
  edges timed exactly by the port's WAIT watcher; READ/SKIP/MATCH ROM; DS18B20 CONVERT T
  (polling), READ/WRITE SCRATCHPAD; Dallas CRC8 in software and on a spare port's CRC unit
  (a port with no pins shifting the bytes to nowhere). Size: onewire_ds18b20.elf 2496 B text.
- Models (`test/models/ws2812.py`, `onewire.py`): plain-Python cores in clock cycles shared by
  the ISS and cocotb; datasheet tolerance checks. Tests: `model/tests/test_ws2812_onewire_iss.py`
  (10 tests incl. negative controls), `test/test_ws2812.py` (suite `ws2812`: model, exact
  cycles, sigrok rgb_led_ws281x), `test/test_onewire.py` (suite `onewire`, 5-13 min: model,
  exact pad timing vs Maxim spec, sigrok onewire_link + onewire_network, no-device case).
- Port limitations found: (1) the CRC unit sees every port sub-bit, so with multi-sub-bit
  encodings (WS2812, 1-Wire) it cannot run on the bus port itself; (2) no per-port flag for
  "the TX FIFO ran dry mid-stream" (WS2812 underrun is inferred from busy at the end time and
  misses gaps of a few cycles); (3) every slot's 14 samples land in the RX FIFO, so the CPU
  must pop each word (depth 4) even when only one sample matters.
### 2026-12-12 — cheap port upgrades (Plan 3, Task 1)
- Rules (ports.py docstring + Plan 2 pinned table): WAIT[2] start on event: when the condition
  is met at cycle E, START_AT = E + PERIOD is armed in that cycle; from the WAIT write until then
  no transfer starts (the word that clocks a receive can be queued in advance). A timeout keeps
  the hold (nothing to receive); a START_AT write or a WAIT with [2] = 0 ends it. PERIOD must not
  change while such a WAIT is armed. STATUS[10] = WAIT armed and not fired. GPIO aliases
  0x2000_0110 OUT_SET, 0x114 OUT_CLR, 0x118 OE_SET, 0x11C OE_CLR (write-1-to-set/clear,
  write-only, sub-word stores touch only their bytes). A late OUT_AT now acts next cycle even at
  T = commit - (2^31 - 1): RTL fix `oat_fire |= oat_w & ~ldiff[31]` (no new flops); the formal
  assume that excluded this corner is gone.
- Order followed: ports.py/iss.py -> gpu_iss.py (independent: own soe/st_ev/oat_now state,
  16 new coverage features) -> mt_port.v (one flop wait_soe + a 32-bit add), mt_mmio.v ->
  formal (spec model f_soe/f_sev, new asserts: event arms E + P, late OUT_AT acts next cycle,
  STATUS[10], hold blocks starts; 5 new covers; mmio set/clear asserts) -> tests.
- Tests: model/tests/test_ports_plan3.py (ISS, exact cycles; shared PLAN3_PROGRAMS), GPU
  cross-check on those programs (test_gpu_iss.py), 10 new RTL lockstep programs
  (test_core_ports.py), rgen.py ports=True + rgen_ports.py generate start-on-event (with held
  words and a release after a timeout), STATUS[10] reads, GPIO aliases, OUT_AT at the exact wrap
  edge.
- UART (sw/lib/uart.c): RX uses start on event: no software in the sampling path. uart_getc()
  re-arms (WAIT + held dummy word) right after the RX word arrives: the WAIT store is the very
  next instruction after the RX load (value and stop mask preloaded through volatile reads, so
  the compiler cannot put work in between), then the stop bit is checked. That matters for a
  sender a few % fast: its next start edge comes a few cycles after our stop-bit sample (the
  full-chip test_uart_rx_framing_and_baud_errors caught a re-arm 15 cycles late; new ISS test
  test_uart_echo_baud_error_back_to_back_iss, +-4%). getc_timeout uses STATUS[10].
  Smallest P for back-to-back echo, measured on the ISS (24 bytes, every larger even P passes):
  caller's thread 8N1 22 (with uart_getc_timeout 26), 8E1 54 (58); receive thread 8N1 16 (lowest
  tried; timeout 30), 8E1 48 (64). Before start on event the in-thread echo needed P >= ~256.
  Full chip: test_uart_echo_in_thread_back_to_back P = 22 and 34 pass.
- C API: MT_GPIO_OUT_SET/CLR, MT_GPIO_OE_SET/CLR, mt_gpio_set/clear/oe_set/oe_clear,
  MT_WAIT_START, MT_STATUS_WAIT_ARMED, mt_port_wait_arm, mt_port_event_time,
  mt_port_wait_armed, mt_port_recv_on.
- Merged with main (sniffer CFG[30], JTAG/SWD, arch tests): no bit clashes (STATUS[9] RX
  overflow and CFG[30] are main's, WAIT[2] and STATUS[10] are mine); rgen_ports wait_start()
  counts no RX words while sniffing.
- Verified on the merged design: model/tests 712 passed (incl. GPU cross-check of the new
  programs); RTL port lockstep 33/33 (10 new); full chip uart_echo 10/10, uart_rx 1/1,
  uart_hello 8/8, uart_tx 2/2, spi 8/8, all_four 5/5, system 12/12; formal mmio bmc+prove,
  pinmux bmc+prove; Verilator -Wall clean. GPU port fuzz (100k programs, 500 cross-checked on
  the Python ISS every cycle, 0 disagree, 159/159 port features incl. the 16 new); its 4
  coverage-picked seeds (test/selected_port_seeds.txt, regenerated) pass the RTL lockstep. Random RTL lockstep on the final code: 125 rgen ports=True +
  125 rgen_ports seeds, all pass. Formal port: bmc, prove (unbounded) and cover all PASS.
  Before the merge: 200 + 200 random seeds, port prove/cover.
- Area, combined design (place-estimate AREA 2, unc 0.15, hold margin 0.05): CALIBRATED
  util_ci_dpl 68.4% (rows 67.5%, raw 70.9%) vs main's 66.3%; hold met at every corner (slow
  0.274, typ 0.136, fast 0.047); setup slow -0.005 (typ +6.0). Before the merge this task alone
  measured 66.7% vs 66.4%. Synthesis only, same tools, same day: main 544,372 um^2,
  main + this task 553,337 um^2 (+8,965 um^2, +1.6%; one adder now+PERIOD, a 32-bit mux on
  start_time and the soe flop per port, plus the GPIO alias logic; not split by feature).
  Within the 70% budget, but it adds logic to a routing-congested chip; per-feature synthesis
  would show which part to drop first if agent V needs the room.
- Next: sw/lib/spi.c CS# could use GPIO_OUT_SET/CLR instead of read-modify-write; all_four.c
  RX could use start on event too (check the IMEM size).

### 2026-12-12 — write-up and datasheet updated for the merged work
- `docs/writeup/WRITEUP.md` (~5,300 words of prose): JTAG, SWD, sniffer ("the chip debugs its
  own bus"), riscv-arch-test 39/39, demo-board loader, IMEM sizes after LTO; coverage,
  mutation (with survivor analysis) and gate-level status marked preliminary with branch
  commits; physical design: area 90.9% -> 66%, gds #4 routing congestion, latch register file
  and other variants (preliminary, b5577c4), TSPC/HLFF rejected; port limitations from the
  driver work. `docs/info.md`: protocol list, CFG[30] SNIFF rules, JTAG/SWD drivers and pins,
  demo-board loader command. Remaining TODOs: the write-up's appendix.

### 2026-12-12 — RISC-V architectural tests (riscv-arch-test, ACT4) on ISS and RTL
- `scripts/arch-test.sh` (suite `arch_test` in run-tests.sh) runs the official suite's RV32E
  `E` tests (39) on the ISS and the RTL core: **39/39 pass on both, 156/156 checks**
  (signature ELF: signature equal to the reference word for word; self-checking ELF: reaches
  RVMODEL_HALT_PASS). Negative controls: one changed expected word fails on both models; a
  mutated `sra` fails E-sra/E-srai on the RTL. Details: `verif/arch-test/README.md`.
- Reference model: QEMU (`qemu-system-riscv32 -M none -cpu rv32e`, already on the machine)
  instead of Sail (not installed); ACT4's own sig_modify builds the self-checking ELFs.
- Suite cloned (owner-approved, shallow, sparse, read-only) into tools/riscv-arch-test
  (commit 0c9b3c9, branch act4). Not run: M/Zmmul/Zba/Zbb/Zbs/Zca/Zcb (not implemented) and
  the privileged tests (need standard M-mode CSRs). rvtest_config.h hand-written (riscv-udb
  not installed).
- 4 KB limit: tests need 16-129 KB code and ~32 KB data, so `verif/arch-test/tb_arch.v` builds
  the unchanged mt_core/mt_periph with IAW = 16, DAW = 14 and behavioural memories with
  mt_sram timing; src/ untouched. Known limit: on a mismatch the ACT failure report loads
  from IMEM, so a failing test stops with ERR_ACCESS instead of printing (still a fail).
### 2026-12-12 — JTAG and SWD hosts in C (debug protocols, existing port hardware only)
- `sw/lib/jtag.c` + `include/jtag.h`: two ports started with START_AT on the same cycle
  (port A: TCK clock-out + TDI + TDO in, mode 0, LSB first; port B: TMS only), so TMS/TDI
  change together on every TCK fall. TAP state tracked in C; `jtag_goto()` = BFS shortest
  TMS path to any of the 16 states; `jtag_scan()` IR/DR of any length (32-bit words, TCK
  stops low between words), LATE reported. P >= 8 (TDO goes through the 2-flop synchronizer).
- `sw/lib/swd.c` + `include/swd.h`: one port (SWCLK clock-out, SWDIO out = in on uio[2]).
  Turnaround: the port cannot change a pin's direction on an exact cycle, so the driver
  switches the port between push-pull (host sends) and open-drain-all-ones (released, still
  sampling) with a CFG write while the port is idle (SWCLK stopped low; SWD allows that, each
  turnaround is still exactly one clock). Needs the SWDIO pull-up ADIv5 asks for. Parity both
  ways, ACK OK/WAIT (retried, counted)/FAULT/none, line reset, JTAG-to-SWD 0xE79E.
- Examples: `jtag_idcode.c` (chain enumeration by IDCODE, total IR length, BYPASS chain test
  with a random pattern, IDCODE through a BYPASSed device, IR scan ending in Pause-IR) .text
  2108 B; `swd_mem.c` (DPIDR, power-up, AP IDR, MEM-AP word write/read back, FAULT ->
  STICKYERR -> ABORT -> recovery) .text 2164 B.
- Models `test/models/jtag_tap.py` (1149.1 TAP chain, 2 devices IR 4 + 5) and
  `swd_target.py` (SWJ-DP + MEM-AP + memory, resolves SWDIO, flags contention, WAIT and
  parity-error injection). Tests `test/test_jtag_swd.py` (suites `jtag`, `swd` in
  run-tests.sh): JTAG at P = 8/13/40, SWD at P = 8/12/33 + WAIT retry + bad parity + no
  switch sequence; each checks the program's DMEM results, the model's log, and sigrok's
  `jtag` (every state + every IR/DR bit string) and `swd` (every request/ACK/data word)
  decoders against the model. All 10 pass.
- Port limitations found: no timed direction switch for a bidirectional pin (worked around
  as above; costs a clock pause per turnaround); TCK/SWCLK stop between words whenever the
  word width changes; WIDTH max 32 so longer scans are split (clock pauses, allowed).
### 2026-12-12 — edge capture "sniffer" port mode (Plan 3, Task 2)
- Rule (ports.py docstring, Plan 2 pinned decisions): CFG[30] SNIFF. While set (CFG value
  after this cycle's write), each cycle n whose in-pin level differs from cycle n-1's pushes
  `(level << 31) | NOW[30:0]` into the RX FIFO; full FIFO -> word dropped + STATUS[9]
  RX_OVERFLOW. Shifter RX words are not pushed while sniffing (TX etc. unchanged). Works with
  ENABLE = 0 (capture-only port claims no pins). One pin per port. Do not change the in pin
  in a CFG write whose result has SNIFF set (ISS and RTL select the pin one cycle apart).
  Pins 0..6 are captured at the pin-mux output: pad edge = word time + 1.
- RTL (src/mt_port.v): a 2:1 mux in front of the RX FIFO write (data + strobe), reusing
  prev_in; no new registers. Area (place-estimate, AREA 2, UNC 0.15, HOLD 0.05):
  CALIBRATED util_ci_dpl 66.3% (baseline 66.4%: no measurable change); timing met.
- C API (metronome.h): mt_port_sniff_start/stop/read, mt_port_rx_count, mt_sniff_level,
  mt_sniff_time (extends the 31-bit time), mt_port_overflowed, MT_CFG_SNIFF.
- Demo sw/examples/sniff.c: thread 0 UART TX, thread 1 captures pin 0 into DMEM and decodes
  the bytes in C from the edge times. Keeps up with any data for P >= 32.
- Tests: model/tests/test_sniff.py (ISS rules + the C demo vs pad edges), GPU ISS (own
  implementation + 8 coverage features; 20k-seed fuzz, 1000 cross-checked, 0 disagree, all
  143 port features hit; test/selected_port_seeds.txt regenerated), rgen_ports (15% of
  configurations sniff, own random stream; rgen.py masks bit 30), RTL lockstep programs
  sniff_* (negative control: NOW+1 timestamp mutant fails 3), formal/port.sby (push ==
  edge, word == {level, NOW}, FIFO count, overflow rise/fall), full chip test/test_sniff.py
  (captured edges == pad waveform exactly; sigrok on the pad VCD and on a VCD rebuilt from
  the edges; C decode; device model; overflow at P = 6). Results: model 673 pass, RTL
  lockstep 178/178 (23 hand + 4 selected + seeds 0-150), full chip 4/4, port.sby bmc/prove/
  cover PASS.
- Next: merge into main (other agent's port features touch the same files: conflicts expected
  only in the CFG mask line and adjacent blocks).

### 2026-12-11 — demo board loader (RP2350 MicroPython firmware + DemoBoardBackend)

- `tools/mtload/rp2350/mtload_fw.py`: runs on the TT demo board under the `ttboard` SDK; selects
  the project, RP2350 drives ui_in, clock 60 MHz (or slower), resets, then bridges USB serial
  frames ([len_hi, len_lo, bytes] -> len MISO bytes, the FPGA bridge's framing) to bit-banged
  SPI mode 0. Stalled frames are dropped before touching the chip. Length-0 commands: exit,
  uo_out logic capture, chip reset.
- `DemoBoardBackend` (`--backend demoboard`, `--clock-mhz`, `--fw-on-board`; `Rp2350Backend` is
  now an alias): uploads the firmware through the raw REPL, waits for its banner, then the same
  transfer() as FpgaUartBackend; plus capture() and reset_chip().
- `tools/mtload/tests/test_demoboard.py` (14 tests): firmware under CPython with a fake ttboard
  driving a Python model of mt_spi_dbg, behind a fake USB port emulating the raw REPL; covers
  the whole Loader path (ELF load, run, status, regs, PCs, step). A mutation (MISO sampled after
  SCK rises) fails 4 tests.
- Next: owner checks the VERIFY list in `tools/mtload/README.md` on a real demo board (ttboard
  API names, USB stdio binary mode, clock accuracy at 60 MHz).

### 2026-12-11 — link-time optimization for C programs (IMEM headroom)
- `sw/Makefile`: `-flto` (+ `-fno-unwind-tables -fno-asynchronous-unwind-tables`). IMEM
  (.text) before -> after: all_four 3912 -> 3372 (-540), i2c_eeprom 2940 -> 2572,
  uart_echo 2840 -> 2520, spi_flash 1724 -> 1560, uart_hello 976 -> 836, every other
  program 20-48 B smaller.
- `sw/lib/mem.c`: memset/memcpy/memmove/memcmp (byte loops). Built as a plain non-LTO object
  (calls GCC makes after LTO could not be resolved against LTO bytecode) with
  `-fno-tree-loop-distribute-patterns` (else memset's own loop becomes a call to memset).
- Pitfall found and fixed: LTO assumed no one outside the program uses its globals, so it
  deleted write-only result buffers (uart_echo `rxbuf`, all_four `echo_buf`) and folded
  host-set non-volatile parameters to their initial values. The host reads/writes DMEM by
  ELF symbol, so `-fno-ipa-reference-addressable` turns that analysis off (costs 32-36 B).
  New `sw/tests/libc.c` + `model/tests/test_sw.py::test_libc_mem_and_lto_globals` check
  both (fails without the flag) and the four mem functions.
- No driver timing changed: the UART receive-thread loop compiles to the same instructions;
  model, core, system, proto_*, i2c_*, all_four, fpga_wrapper suites all pass.

### 2026-12-11 — four protocols at once (Plan 2, Task 8)
- `sw/examples/all_four.c`: thread 0 UART (banner + 8-byte echo), thread 1 SPI NOR flash
  (JEDEC, WREN, page program, WIP polling, read back), thread 2 I2C EEPROM (page write, ACK
  polling, random + sequential read), thread 3 timed blink; all start at a common cycle
  `t_start`; `run_mask` picks which threads do their job.
- Port budget: the drivers need 5 ports (UART 2, SPI 1, I2C 2). Port 0 = UART TX (FIFO) and
  RX on one port: the port's WAIT watcher timestamps the start edge, the thread samples the
  bits itself with mt_wait_until() + GPIO_IN at E + P/2 + (i+1)P. Port 1 SPI (CS# by GPIO_OUT,
  written whole: the SPI thread is its only writer), ports 2/3 I2C SCL/SDA, blink on uio[4]
  open-drain via GPIO_OE (blink thread is its only writer). No read-modify-write races: GPIO
  registers have no set/clear aliases, so each has exactly one writer thread.
- Pins: UART TX uo_out[0], RX uio[2]; SPI SCK uo_out[1], MOSI uo_out[2], CS# uo_out[3],
  MISO uio[3]; I2C SDA uio[0], SCL uio[1]; blink uio[4].
- Code size: 3960 B of 4096 B IMEM (first draft 5136 B). Cuts: i2c.c has no division (new
  field `q` = period/sub, -180 B libgcc), i2c_write/read/write_read share one body (-380 B in
  i2c_eeprom), drivers share `mt_port_setup()` (sw/lib/port.c, new in metronome.h with
  MT_CFG_* bits) instead of one inlined mt_port_config() each, app writes CS# itself so
  spi_select/deselect (by-port CS# option) are not linked. i2c_eeprom.elf 3469 -> 2949 B,
  spi_flash.elf 1800 -> 1724 B. -flto would save another ~700 B (not used; needs memset).
- RX bug found while building it: arming the next start-bit watcher after the stop-bit
  sample was ~P/2 late at P = 64, each late arm shifted the next byte's sampling and the
  error accumulated (byte 5 off by a bit). Fixed by arming WAIT_FALL during data bit 7.
- `test/test_all_four.py` (suite `all_four`, ~70 s): DMEM results, device models, sigrok
  (uart/spi/i2c) and I2C timing rules per protocol, open-drain, then each protocol ALONE
  (run_mask = 1 thread): its pins change at exactly the same picosecond as with all four
  (UART 143, SPI 874, I2C 518, blink 41 changes). Negative control: delaying the blink's
  start by 4 cycles only when thread 2 runs is caught; a 2-cycle delay is not visible at
  all (a thread issues every 4th cycle, so mt_wait_until() resolves to the thread's slot).
- Regression after the driver changes: model 660, i2c sim/400k/100k, proto spi/uart echo/
  uart hello, ports, system: all pass.

### 2026-12-11 — GPU model of the timed ports; RTL/ISS open question on WAIT timeouts
- `model/metronome/gpu_iss.py`: `BatchISS(..., ports=True, inputs=[{cycle: gpio_in}])` is a
  second, independent implementation of the ports (Plan 2 rules + ports.py docstring + crc.py),
  vectorised over lanes x 4 ports: FIFOs, bit timing, clock modes, START_AT/OUT_AT/LATE,
  WAIT/EVENT_TIME, RX overflow, CRC (the rule is only in `crc_next`; reflected POLY is taken
  pre-reflected, as crc.py now says), the pin mux with open-drain and registered pads, GPIO_IN.
  `trace_hash` hashes pad_out_val/pad_out_oe in every cycle; 135 port coverage features.
- `model/metronome/rgen_ports.py` (`gen_port_program`): deadlock-free random port programs
  (one port per thread, configure only when idle and after any WAIT fired, bounded TX, RX pops
  only of words that will arrive, every WAIT with a timeout, near START_AT/OUT_AT, CRC regs,
  reads of every register incl. other ports and unmapped offsets, changing gpio_in).
- `model/gpu_port_fuzz.py`: 100k programs x 6000 cycles on the GPU in 320 s (1.9 M
  lane-cycles/s, ~3 GB; launch-bound at ~30-40 ms per step whatever the batch size, so use
  50k-lane batches); 10000 of them on the Python ISS (CPU processes): **0 disagree** on
  registers, PCs, status, DMEM, GPIO, every port's state and the every-cycle pad hash. All
  135 port features hit; greedy cover picks 2 seeds -> `test/selected_port_seeds.txt` ('#'
  line names the generator), run by the `ports_selected` suite in run-tests.sh
  (`test_core_ports.py::test_port_random_lockstep`, seeds from `PORT_SEEDS`). The 20
  hand-written port programs also match on CPU and CUDA (`model/tests/test_gpu_iss.py` keeps
  a short 900-cycle version).
- RTL: 600/600 rgen_ports programs (seeds 0..599) and the 2 selected seeds pass the port
  lockstep (after main's 1 ns gpio_in settle fix in lockstep.py).
- **Open question (owner/RTL): WAIT timeout when PERIOD changes while the WAIT is armed.**
  ISS: deadline fixed at the WAIT (`n + to*P`, P at that time). RTL (`mt_port.v`
  wait_pcnt/wait_tcnt): reloads the period counter from the current PERIOD at each period.
  Minimal case: PERIOD=5, CFG in pin 15, WAIT fall|8<<16 (commits cycle 39), PERIOD=10,
  read EVENT_TIME: ISS returns 79 (timed out), RTL is still waiting at cycle 83. Plan text
  ("timeout in periods") allows both; rgen_ports avoids the case until it is decided.

### 2026-12-11 — random lockstep covers the timed ports
- `model/metronome/rgen.py`: `gen_program(seed, n, ports=True)` adds port atoms (configure
  after an idle-wait, transfers with exact RX pops incl. overflow, START_AT, OUT_VAL/OUT_AT incl.
  late, STATUS/W1C, WAIT with timeout + EVENT_TIME, CRC regs, reads). Thread h uses only port h
  (x15 reserved); half the programs give the threads disjoint output pins so ports 1..3 reach
  the pads. `inputs` = changing gpio_in bits 7..19. `ports=False` programs are unchanged.
- `model/tests/test_rgen_ports.py`: 300 seeds terminate on the ISS, stay on their own port,
  and cover every port register and corner (LATE, timeout, overflow, clock, CRC TX/RX feed,
  open-drain, every port visible on a pad).
- `test/test_core_random.py`: `RANDOM_PORTS=1` runs those programs in lockstep;
  `scripts/run-tests.sh` adds `random_port_*` shards (`RANDOM_PORT_COUNT`, default 100).
- `test/lockstep.py`: (1) after changing gpio_in it waits 1 ns before sampling (cocotb applies
  the write after the callback, so a GPIO_IN load retiring in that cycle was traced with the old
  level: 14 false mismatches in the first 3000 seeds, harness only, not RTL or ISS); (2) the run
  only ends once every port is idle (nothing shifting, no word queued on an enabled port, no
  OUT_AT pending), so late START_AT waveforms are compared after the threads stop.
- Results: 3000/3000 (seeds 0..2999) and 6000/6000 (10000..15999) port programs match the ISS
  instruction by instruction and on every pad, every cycle. No RTL-vs-ISS mismatch found.

### 2026-12-08 — session 2
- Owner approved the design doc and Plan 1; chose native execution; asked for GPU offload where possible (see above).
- Owner said CPU/RAM are free this session: setup-tools.sh now runs its installs in parallel and resumes downloads; scripts/run-tests.sh runs all suites in parallel.
- Task 1: tools in `tools/` — OSS CAD Suite 2026-12-08 (Yosys 0.71+, Icarus 14 devel, Verilator 5.055, sby, eqy), xPack GCC 15.2.0-1 (has rv32e/ilp32e libgcc), venv (cocotb 2.1.0, pytest 8.4.2, pyelftools, numpy, ciel 3.3, torch 2.15+cu132 with CUDA working), riscv-formal, IHP PDK `e73adb40…` via ciel (the hash LibreLane 3.1.0rc1 validates; ttihp27a uses that LibreLane for sg13cmos5l). Found and fixed: OSS CAD `vvp` wrapper breaks cocotb (see CLAUDE.md); template Makefile used `$(PWD)` (now `$(CURDIR)`).
- Task 2: ISS + 46 tests; refinements pinned in Plan 1 (W-cycle effects, write-1-to-start THREAD_ENABLE, trap flag, fault rules).
- Task 3: crt0/link.ld/hart.c/metronome.h/sw Makefile/elf.py; stacks are 512 B each (plan said 1 KB, which would fill 4 KB DMEM).
- Task 4: `src/mt_sram.v` (AW=10 → 1024x32, AW=11 → 2048x32), IHP behavioural models in `test/sram_model/`, 3 cocotb tests. Blackbox for local Yosys is `synth/sram_bb.v` (not in `src/`, so the TT flow does not see a second definition). Each mutation check so far was caught by the tests.
- Task 5: `mt_core` (F/D/X/W barrel, PCs stored as IMEM word index), `mt_decode`, `mt_alu`, `mt_regfile` (sync-read flops, SRAM-swappable), `mt_mmio`; `test/tb_core.v`, `test/lockstep.py` (per-instruction + final-state compare), `test/test_core.py` (12), `model/metronome/rgen.py` (atom-based random programs; branches never land inside loops or NOW/WAIT pairs), `test/test_core_random.py` (seeds via `RANDOM_SEEDS`), sharded in `scripts/run-tests.sh`. Verilator `-Wall` lint clean. Icarus gotcha found: a function called in a continuous assign only re-evaluates on its arguments — pass every input as an argument.
- Trace port is always present (not under `ifdef MT_TRACE`); unused at the top it is removed by synthesis. Added `tr_trap`.
- Task 6: `mt_spi_dbg` (SPI target, synchronized into clk), core debug ports (run/halt, step, PC, register access borrowing idle regfile ports), `mt_top` (memory arbitration, pin map, input synchronizers), `tt_um_metronome_protocol_emu`, `tools/mtload` (async Loader, cocotb SimBackend; FPGA/RP2350 backends stubbed for Plan 3), `sw/examples/blink.c`, `test/test_system.py` (12), `test/test.py` (pins only, for GL), `docs/info.md`, info.yaml pinout. Bugs found by the tests: SPI read missed a cycle of SRAM latency; debug register read "done" one cycle late; a test-file name clash (`EBREAK` status vs instruction). `WAVES=0` disables the tb FST dump for long runs.
- Task 7 (session 2, 2026-12-10): riscv-formal on mt_core (44 checks, thread 0 vs RV32I with
  threads 1-3 and all inputs unconstrained; PMA map = memory map; assumptions documented in
  `formal/core_rvfi/wrapper.sv`); property proofs in `formal/` (isolation, spi_dbg, mmio:
  BMC + unbounded proof by PDR/k-induction portfolio; regfile_equiv: SRAM regfile == flops).
  riscv-formal found an RVFI-adapter bug (operands must be reported on traps), not an RTL bug.
  Depths must be multiples of 4 (thread 0 retires every 4th cycle).
- Mistake + fix: a planted mutation (SPI wmask = 1111) was committed in d806fda because the
  helper used `git diff`, which ignores untracked files; caught by the system tests on the next
  run, fixed in ad90091. Mutation checks now always back up and restore with `cp`.
- Task 8: register file moved to two IHP 2P_64x32 macros (`mt_regfile USE_SRAM=1`; flops for
  FPGA with USE_SRAM=0). DMEM enable decoupled from jump-target fault logic (timing).
  `scripts/synth-area.sh`, `scripts/sta.sh`, `scripts/sta-resized.sh`; `src/config.json` has the
  4 macros (floorplan in its comments), `librelane_plugin_sram_pdn.py` + `odb_stripes.py` +
  `src/pdn_cfg.tcl` from TinyTapeout/ttihp-cmos5l-sram-example; `src/sram_bb.v` blackboxes.
- GPU (owner asked to use it to cut CPU load): `model/metronome/gpu_iss.py` is an independent
  second ISS in PyTorch; `model/gpu_fuzz.py` runs 100k programs on the GPU, cross-checks 2000
  against the Python ISS (0 disagreements) and picks 7 coverage seeds
  (`test/selected_seeds.txt`, run by run-tests.sh). Found generator gaps (no access / jump-target
  faults, no +2/+3 misaligned words), fixed. Owner: keep GPU work to things that cut CPU load.
- `scripts/jobs.sh` sizes every parallel run to the cores idle right now and free RAM (keeps 4
  cores + 3 GB for the desktop). Owner wants spare capacity used; check it when launching.
- Local hardening tools: OpenROAD/OpenSTA via micromamba (`tools/eda`), LibreLane 3.1.0rc1 in
  the venv, KLayout 0.30.14 (`tools/klayout-env`), Magic 8.3.712 / Netgen 1.5.336 built from
  source (`tools/magic`, `tools/netgen`, build deps in `tools/buildenv`). Not yet in
  setup-tools.sh. The RTL simulator is the bottleneck in lockstep, so a GPU ISS only pays off for ISS-only fuzzing at large scale; revisit in Plan 2 (coverage closure) rather than force it now.

### 2026-12-08 — session 1
- Read the competition post; listed requirements and tools for the owner.
- Cloned `TinyTapeout/ttihp-verilog-template` into `protocol-emulator/`; set `tiles: "8x4"`.
- Template cocotb test passes (cocotb 2.1, Icarus 12). Found that spaces in the path break
  cocotb's Makefile; owner approved renaming the folder to `jane-street-asic`.
- Machine has: git, Python 3.14, Yosys 0.52, Icarus 12, GTKWave, Magic 8.3.105 (system).
  Missing: KLayout, Docker, Nix, SymbiYosys, Verilator, RISC-V GCC, `gh`. Owner wants
  **local installs only**.
- Reference material: TinyTapeout `ttihp-cmos5l-sram-example` (SRAM power integration),
  Ken Pettit's IHP SRAM walkthrough. Competitor PRISM = TinyQV + microcoded engine.
- Decisions (owner): mixed execution model, software-heavy; SRAM instruction memory; C only;
  approach A (barrel RV32E, 4 threads, XMOS-style timed ports); SPI load port; maximum
  verification; resumable across accounts.
- Wrote design doc, `CLAUDE.md`, this file.
- Owner answers: has a team; no logic analyzer for now; local git only (no GitHub yet);
  top module placeholder `tt_um_metronome_protocol_emu`; work as early as possible.
- Wrote Plan 1 (foundation + core): toolchain, Python ISS, C runtime, SRAM wrappers, barrel
  core with lockstep + random tests, SPI load/debug + top, formal, area/timing + local
  hardening attempt.
- Registration: only the Jane Street sign-up form (for updates); the final submission form
  will appear on the blog post near the deadline.
