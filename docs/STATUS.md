# Status and handoff log

Newest entries at the top. Each session: add what was done, decisions made, and the exact next
step, so a fresh session (possibly on another account) can continue.

## Current state (2026-12-11, end of session 4) — READ THIS FIRST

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

**Rules decided (in ports.py docstring + Plan 2):** PERIOD/WIDTH must not change during a
transfer; PERIOD must not change while a timed WAIT is armed. Pads are registered (pins change
1 cycle after internal time). Candidate port improvements (not done): WAIT "start on event"
(UART RX), STATUS "WAIT armed", I2C clock-stretch follow, START_AT per FIFO word, clock duty.

**Facts:** die 1724.16 x 710.64 um, pins top edge x 30..191 um; IMEM/DMEM 2 x 1P_1024x32
(23% of die); register file flops (USE_SRAM=0); IMEM nearly full (i2c_eeprom.c 3.5 KB of 4 KB);
slow-corner timing ~-2 ns at 60 MHz pre-layout, typ fine. Owner wants spare CPU/GPU/RAM used
(scripts/jobs.sh sizes jobs, keeps 4 cores + 3 GB free) and wants the GPU used to cut CPU load.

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
