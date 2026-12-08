# Status and handoff log

Newest entries at the top. Each session: add what was done, decisions made, and the exact next
step, so a fresh session (possibly on another account) can continue.

## Current state (2026-12-08, end of session 1)

**Phase:** design doc written and owner's open questions answered (section 13). Plan 1
written. No tools installed, no RTL yet.

**Next step (start of session 2):**
1. Ask the owner to confirm the design doc and Plan 1
   (`docs/superpowers/plans/2026-12-08-plan1-foundation-core.md`), and to choose the
   execution method: subagent-driven, or native (recommended: the tasks depend tightly on
   each other's interfaces).
2. Execute Plan 1 starting with Task 1 (local toolchain into `tools/`, no sudo).
3. Later: write Plan 2 (timed ports + protocols) and Plan 3 (physical, FPGA, write-up).

## Log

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
