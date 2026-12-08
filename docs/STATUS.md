# Status and handoff log

Newest entries at the top. Each session: add what was done, decisions made, and the exact next
step, so a fresh session (possibly on another account) can continue.

## Current state (2026-12-08)

**Phase:** design doc written, **awaiting owner approval**. No RTL yet.

**Next step:** owner reviews
`docs/superpowers/specs/2026-12-08-protocol-emulator-design.md` and answers its section 13
(GitHub username/repo, solo or team, logic analyzer). After approval: write the
implementation plan in `docs/superpowers/plans/`, then start week 1 (local toolchain, core,
ISS, SPI loader, early GDS run with SRAM).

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
