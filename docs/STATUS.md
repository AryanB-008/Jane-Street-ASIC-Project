# Status and handoff log

Newest entries at the top. Each session: add what was done, decisions made, and the exact next
step, so a fresh session (possibly on another account) can continue.

## Current state (2026-12-08, session 2)

**Phase:** design doc and Plan 1 **approved by the owner**. Executing Plan 1, Task 1.

**Execution method (owner, session 2):** native (one agent, tasks in order, interfaces kept
consistent). Owner wants the GPU (RTX 4060, 8 GB, driver 580) used where it can carry load,
because the CPU is often busy. The EDA tools are CPU-only, so the GPU plan is: a batched,
vectorised version of the Python ISS (PyTorch from pip, which bundles its own CUDA runtime, so
no system install) to run thousands of random programs in parallel for golden traces and
ISS-level fuzzing (Plan 1 Task 5 step 5 and later). RTL simulation stays on the CPU.

**Done:** Plan 1 Tasks 1–7 (… formal). Task 8 mostly: area, pre-layout timing, SRAM register
file, SRAM macro integration in `src/config.json`. **In progress:** local hardening (Magic and
Netgen being built from source under `tools/`, LibreLane 3.1.0rc1 + KLayout installed) to
check the SRAM power scheme and placement before the repo goes to GitHub.
**Local hardening result (2026-12-10):** `scripts/harden-local.sh` gets through LibreLane steps
1-11 (Verilator lint, Yosys synthesis with all 4 SRAM macros as blackboxes, unmapped-cell,
synth, assign and macro-instance checks: all pass) and stops at step 12 (STA pre-PnR):
`invalid command name "sta::scenes"`. LibreLane 3.1.0rc1 needs the 2026 OpenROAD it pins via
Nix; conda's newest OpenROAD (litex-hub 2.0_12381) is too old. Options, owner to choose:
  (a) nix-portable with the system bwrap (works here; unprivileged userns is blocked by
      AppArmor) to fetch LibreLane's exact pinned toolchain from the FOSSi cache. Needs the
      owner's OK: the auto-mode permission check blocked running it (downloaded binary +
      adding the cache's signing key).
  (b) Publish the repo to GitHub and use the tt-gds-action (the intended path anyway).
  (c) Build OpenROAD from source with conda-forge deps (1-2 h CPU, fragile).
**Owner chose (b), 2026-12-10:** repo git@github.com:AryanB-008/Jane-Street-ASIC-Project.git
(SSH). History cleaned before the first push (no AI co-author lines; TT template commit folded
into the first commit, template credited in README). Top module renamed to
`tt_um_metronome_protocol_emu` (team-neutral, owner's choice). `main` pushed with permission.
Every further GitHub action (push, reading workflow runs with gh, ...) needs the owner's
explicit permission each time (CLAUDE.md top-priority rule).
**Next step:** with permission, read the gds/precheck/gl_test workflow results and fix what
the full hardening reports (SRAM power, DRC, LVS, timing); write Plan 2 meanwhile. Expect the
fpga workflow (iCE40) to fail: an 8x4 design does not fit; the Boolean Board is the FPGA target.

**Key numbers (2026-12-10):**
- Area (Yosys, typ): logic 76k um^2 (6.2% of die); SRAMs 386k um^2 (31.5%): IMEM+DMEM
  1P_1024x32 (2 x 416.64 x 336.46) + register file 2P_64x32 (2 x 702.83 x 74.87).
  Total 37.8% of the 1724.16 x 710.64 um die. The flop register file was 194k um^2 (16%).
- Timing (OpenSTA after OpenROAD repair_design/repair_timing, no wires): 60 MHz met at typ (and
  83 MHz); slow corner (1.08 V, 125 C) has ~0 ns slack at 60 MHz (critical path ~16.5 ns:
  register-file SRAM clk->q 5.1 ns, address adder, DMEM SRAM setup). Worst-case guarantee is
  ~50 MHz; 60 MHz stays the target (room-temperature boards). Plan 2 may add a pipeline stage
  if wires eat the margin.
- Pins of the 8x4 tile are all on the top edge, x = 30..191 um.
- Formal on the current RTL (SRAM register file): riscv-formal 44/44 PASS; isolation, spi_dbg,
  mmio BMC + unbounded proofs PASS; regfile_equiv PASS (`make -C formal`, `make -C formal rvfi`).
- `info.yaml` author is a placeholder ("Metronome team (TODO: owner fills in names)"): the TT
  tool refuses an empty author. **Owner: fill in names (and discord) before submission.**

**Verification so far:** 251 model tests (ISS, C runtime, generator); cocotb: SRAM 3, top 1
(GL-safe), system 12 (SPI, loader, halt/step/regs, abort, locking, GPIO pins, blink timing), core 12
directed lockstep tests, random lockstep (`RANDOM_COUNT=2000 scripts/run-tests.sh`: 2000/2000
programs match the ISS instruction by instruction, ~30 s on 24 cores). Hand mutation checks:
4/4 ISS bugs, 1/1 SRAM bug, 6/6 RTL bugs caught (fence.i decode only by directed tests).

**Facts measured:** SRAM macro sizes (LEF): `1P_1024x32` 416.64 × 336.46 µm; `1P_2048x32`
416.64 × 626.70 µm; `2P_1024x32` 685.49 × 385.37 µm. Two 1024x32 = ~23% of the 1724 × 710 µm
die; two 2048x32 would be ~43%. Smoke C program: 112 B of code.

## Log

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
