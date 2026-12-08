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

**Done:** Plan 1 Tasks 1–6 (toolchain, ISS, C runtime, SRAM wrapper, barrel core + lockstep,
SPI load/debug port + chip top + loader).
**Next step:** Plan 1 Task 7 — formal checks (riscv-formal on the core via an RVFI wrapper for
one thread; thread isolation; SPI port properties; MMIO WAIT_UNTIL). Then Task 8 (area/timing
estimate, SRAM config.json integration, local hardening attempt). Then write Plan 2.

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
- Task 6: `mt_spi_dbg` (SPI target, synchronized into clk), core debug ports (run/halt, step, PC, register access borrowing idle regfile ports), `mt_top` (memory arbitration, pin map, input synchronizers), `tt_um_metronome`, `tools/mtload` (async Loader, cocotb SimBackend; FPGA/RP2350 backends stubbed for Plan 3), `sw/examples/blink.c`, `test/test_system.py` (12), `test/test.py` (pins only, for GL), `docs/info.md`, info.yaml pinout. Bugs found by the tests: SPI read missed a cycle of SRAM latency; debug register read "done" one cycle late; a test-file name clash (`EBREAK` status vs instruction). `WAVES=0` disables the tb FST dump for long runs.
- GPU: the batched GPU ISS is not built yet. The RTL simulator is the bottleneck in lockstep, so a GPU ISS only pays off for ISS-only fuzzing at large scale; revisit in Plan 2 (coverage closure) rather than force it now.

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
  top module placeholder `tt_um_metronome`; work as early as possible.
- Wrote Plan 1 (foundation + core): toolchain, Python ISS, C runtime, SRAM wrappers, barrel
  core with lockstep + random tests, SPI load/debug + top, formal, area/timing + local
  hardening attempt.
- Registration: only the Jane Street sign-up form (for updates); the final submission form
  will appear on the blog post near the deadline.
