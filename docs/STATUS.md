# Status and handoff log

Newest entries at the top. Each session: add what was done, decisions made, and the exact next
step, so a fresh session (possibly on another account) can continue.

## Current state (2026-12-10, end of session 3)

**START OF NEXT SESSION — ask the owner first (owner's rule: every GitHub action needs explicit
permission each time):**
1. Permission to push the local commits on main (ahead of origin/main).
2. Permission to read this repo's GitHub Actions results again (read-only; gh is not installed,
   the public REST API via curl works for statuses; the owner downloads GDS_logs zips).
Then resume the unfinished agent work below (it is all local, nothing GitHub-related).

**Unfinished agent work (git worktrees under .claude/worktrees/, branch worktree-agent-<id>).**
Each was told to make a "WIP:" commit before the session ended; if a worktree still has
uncommitted files, they are the agent's latest work. Review each branch (no attribution lines,
tests pass) and merge into main, or continue the task there:
- agent-a3f6eb9a37c90835d — D: random port programs (rgen ports=True) + RTL port-random lockstep.
  WIP 75945cd: 6000/6000 new port-random seeds pass in RTL lockstep (+14 earlier failures were a
  harness race, fixed with a 1 ns wait after input changes in lockstep.py). No RTL/ISS mismatch.
  To do: re-run core/ports/default-random/model suites after the lockstep.py change, then merge.
- agent-a03027ef0e50f9236 — E: formal properties for mt_port/mt_pinmux (Plan 2 Task 9).
  WIP d3e86d6: pinmux done (bmc/prove/cover, 4 injected bugs caught); mt_port prove passes (yices
  k-ind depth 6), 21 covers reached, BMC to 10. To do: bmc depth 40 -> ~24, prove with all
  engines, bug injection (its script was in /tmp and may be gone), make -C formal, merge.
  Rule gaps found (no RTL bug): PERIOD written during a timed WAIT shifts the RTL timeout (ISS
  fixes it at commit) - document or latch the period; OUT_AT with T = NOW-(2^31-1) sets LATE but
  waits 2^31 cycles (both RTL and ISS).
- agent-a3703b2832dd16f56 — F: UART + SPI C drivers, examples, full-chip tests with device
  models + sigrok (Plan 2 Tasks 4, 5). WIP commit 27c77da: drivers + examples done, 30 ISS
  tests pass, UART echo 7/7 on chip; still to re-run: SPI "no gaps" check (relaxed to READ data),
  uart_hello 7E1 P=23, test_uart_tx, test_uart_rx. Proposes WAIT[2] "start on event" (hardware
  START_AT at event+P) and a STATUS bit "WAIT armed, not fired".
  Session 4 update: all done. test/test_protocols.py 28/28 on the chip (UART hello 8, tx P=2/3/
  65535, echo 7 incl. 4%-fast sender and framing error, SPI flash 4 modes x CS by GPIO/OUT_AT
  with exact CS->SCK timing), model/tests/test_protocols_iss.py 30/30. RX limits: in-thread
  receive needs ~1.5 bit of slack per byte (echo back to back: P >= ~256); background receive
  thread (uart_rx_thread_start) works back to back down to P ~ 53.
- agent-a822426bb26536412 — H: Verilator coverage + mcy mutation testing (Plan 2 Task 10).
  5c1ea05 scripts/coverage.sh: line 96.7%, toggle 76.3%, expr 93.6% (mt_port 88% line, pinmux 42%
  toggle). Gaps: lockstep stops 8 cycles after the last ebreak so late START_AT waveforms are
  never compared (extend extra_cycles / run until ports idle); ports 2/3 unused in directed tests;
  RX overflow, STATUS W1C, WAIT high, PERIOD>=1024 untested. WIP 01248b1 scripts/mutation.sh
  (mcy): equivalence check needs the zero_init fix; full 300-mutant runs not done.
- I: GPU port model — NOTE branch `gpu-ports`, worktree .claude/worktrees/gpu-ports (WIP 6badd51).
  Independent port model in gpu_iss.py (ports=True), rgen_ports.py, gpu_port_fuzz.py: 20 hand
  programs + 200 random match the Python ISS (regs, status, port state, per-cycle pad hash).
  Also made the GPU model replay blocking accesses before the jump-target fault check, as iss.py
  does. To do: 100k run (`tools/venv/bin/python model/gpu_port_fuzz.py --seeds 100000 --batch
  50000 --check 10000`, ~10 min, ~2 GB GPU) -> test/selected_port_seeds.txt; speed up
  test_gpu_iss.py (now ~2.5 min, CPU-device case too big); merge.
- agent-a0fb72afaae41f93c — K: WIP 177caca. CI area breakdown: LibreLane SYNTH_STRATEGY
  "DELAY 4" adds ~11.5k buffers (~94k um^2; try an "AREA x" strategy); one tie-hi cell per flop
  (~38k; every flop is dfrbpq with reset tied high - wiring real resets would remove them); hold
  buffers ~94k (no setup violations; most flops miss hold by ~0.035 ns because 0.25 ns clock
  uncertainty + 0.1 margin at the fast corner; SRAM data inputs -0.705 ns) -> lower hold
  margin/uncertainty. Local OpenROAD half of scripts/place-estimate.sh not written yet. Original
  task: scripts/place-estimate.sh (local OpenROAD placement/utilization
  estimate calibrated on gds #3) and an option table (FIFO depth 2, 50 MHz, 3 ports, 2P
  register file, CTS/hold settings). THIS DRIVES THE NEXT DESIGN DECISION (area).
Merged this session: sigrok tooling (A), CRC unit (B) + smaller CRC (J), device models (C), I2C
driver (G).

**Next decision (needs K's numbers):** bring utilization from 90.9% (gds #3) to ~70%. Likely
combination: FIFO depth 4 -> 2 (also update ports.py FIFO_DEPTH, tests, agent D/E/F/I work),
hold-buffer reduction (CTS/hold settings), maybe 50 MHz (design doc fallback), maybe the 2P
register file again (its power failure may be specific to it). Then push (with permission) and
rerun gds.

**Owner permissions this session:** read-only GitHub Actions results (public REST API via curl;
gh is not installed), Plan 2 approved, pushes of main when asked (each push asked separately).
The owner downloads CI artifacts in the browser when logs are needed (zip in ~/Downloads).

**Done this session:**
- CI test workflow fixed (test/results.xml). First GitHub chip build failed the power-grid
  connectivity check (PSM-0069) at the IR-drop step with the 2P register-file macros; the routed
  DEF from the artifact passes the older local OpenROAD's check. Register file switched back to
  flip-flops (USE_SRAM=0), config has only the two 1P macros. Pushed; CI result pending.
- Plan 2 Tasks 1, 2, 3, 7 done: sigrok-cli + decode library (agent), ISS timed ports
  (model/metronome/ports.py), C port API, CRC unit (agent: src/mt_crc.v, model/metronome/crc.py,
  formal), port RTL (mt_port, mt_ports, mt_pinmux, mt_periph shared by mt_top and the lockstep
  bench), device models (agent: test/models UART/SPI flash/I2C EEPROM), port lockstep (20
  programs, every pad every cycle). Pads are registered (pins change 1 cycle after the internal
  time).
- Agents running (worktrees under .claude/worktrees, merge their branches when done): D random
  port programs, E port formal proofs, F UART+SPI drivers, G I2C driver, H coverage + mutation.
  Next GPU job (owner wants the idle GPU used to cut CPU load): extend model/metronome/gpu_iss.py
  with the port rules (independent second port model), cross-check against ports.py on 100k
  port programs, pick coverage seeds for the RTL port-random lockstep (after D's generator).

**Open problems:** area 67.1% of die with 4 ports (logic 44.2%: four mt_port ~53k um^2 each,
four CRCs ~11k each; flop register file 194k); slow-corner timing -1.97 ns at 60 MHz
pre-layout (typ corner fine). Measured levers (scratch syntheses, 2026-12-10 18:35):
CRC pre-reflected poly DONE (-11k total, mt_crc 11.1k -> 8.4k). Port FIFOs 4 -> 2 deep:
mt_port 61.2k -> 51.1k (-40k for 4 ports, ~63% die) - after agents D/E/F/G finish (they assume
depth 4). 2P SRAM register file: -89k (~56%) if its power issue is understood. IMEM 4 KB -> 2 KB
(512x32 macro, 79.7k vs 140.2k um^2): -60k, but the design doc promises >= 4 KB; last resort.
IMEM is tight: sw/examples/i2c_eeprom.c is 3469 B of 4 KB, so a 2 KB IMEM is out and the
four-protocol demo may need code-size work or an 8 KB IMEM (2048x32, +~120k um^2).
I2C (agent G, merged): two ports (SCL sent as data sub-bits, SDA a second port START_AT a
fixed delay later), meets 100/400 kHz spec timing; clock stretching is only detected (ERR_BUS).
Port changes it proposes (not done): clock gate/stretch follow, START_AT tagged per FIFO word,
programmable clock high time + OUT_AT on the clock pin.
Second gds run (db5bea5, gds #3: 1P macros only, flop register file) failed at step 38
(resizer timing post-CTS): detailed placement could not legalize, utilization 90.9%. Per step:
std-cell 679k um^2 after LibreLane synthesis (79.4% at global placement), +20k repair_design,
+24k CTS, then 5,773 hold buffers (dlygate4sd3) for 5,094 hold endpoints: hold skew -0.47 ns
(CTS adds 6 delay buffers on the SRAM clock path) + 0.1 ns margin. The PSM-0069 errors in that
run are the expected ones at generatepdn (flow never reached IR drop), so the first run's
power failure may be specific to the 2P macros. Test workflow passes. Agent K is building
scripts/place-estimate.sh (local OpenROAD placement estimate, calibrated against this run) to
choose between FIFO depth 2, 50 MHz, 3 ports, 2P register file, CTS/hold settings.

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
