# CLAUDE.md — Metronome protocol emulator ASIC

Read this first in every new session. All project state lives in this repo, because the owner
switches between Claude Code accounts (config profiles) and per-account memory does not carry
over. **Keep the "▶ CURRENT STATE — READ THIS FIRST" block at the top of `docs/STATUS.md`
up to date whenever the state changes (owner, 2026-12-16), and always before a session ends** —
it is what a new account reads first; older notes go below it as history.

## What this is
Entry for the Jane Street protocol emulator ASIC competition
(<https://blog.janestreet.com/protocol-emulator-asic-competition/>), deadline
**2027-01-18 23:59 AoE**. A C-programmable protocol emulator on IHP SG13CMOS5L via Tiny
Tapeout, 8x4 tiles.

- Design doc (source of truth for architecture):
  `docs/superpowers/specs/2026-12-08-protocol-emulator-design.md`
- Progress, decisions log, next steps: `docs/STATUS.md`
- Implementation plans: `docs/superpowers/plans/`

## TOP PRIORITY RULE — GitHub (owner, 2026-12-10; this project only)
- The owner's GitHub account is **AryanB-008**. GitHub is used for this project's repository
  only. **Touch nothing else on GitHub, at any rate**: no other repos, settings, gists, issues,
  PRs, stars, forks, or account changes.
- **Before ANY GitHub-related action, get the owner's explicit permission for that action**
  (this includes `git push`/`fetch`/`pull`/`remote add`, any `gh` command, and API calls).
  Permission for one action does not cover the next.
- **Never add Claude (or any AI) as a contributor**, through git or otherwise: no
  `Co-Authored-By` trailers, no AI attribution lines in commits or PR text, no other authors.
  Commits are authored by the owner's own git config. (History was cleaned of such trailers
  on 2026-12-10 before the first push; the original is in branch
  `backup/before-removing-claude-coauthor`, local only, never push it.)
- Remote `origin` must be git@github.com:AryanB-008/Jane-Street-ASIC-Project.git (SSH). Never
  push anywhere else (the clone came from TinyTapeout's template repo).
- **Standing exception (owner, 2026-12-14):** pushes to the branch `explore-routing` (only that
  branch, only to origin) are pre-approved, together with read-only reading of that branch's CI
  results (public API). It carries `.github/workflows/explore.yml`, which builds chip-config
  variants in parallel. The official TT workflows and `main` are untouched by it; every push to
  `main` (or any other branch) still needs explicit permission. Same no-attribution rule.
- This rule is specific to this project and does not carry over to anything else.

## Owner preferences (must follow)
- **C only** for user programs. The owner is not comfortable with assembly. The only assembly
  in the repo is `sw/lib/crt0.S`.
- **No system-wide installs.** Tools go under `tools/` (git-ignored) via
  `scripts/setup-tools.sh`; activate with `source scripts/env.sh`. Never `sudo`.
- Verification is judged heavily: every feature needs tests; prefer multiple independent
  checks (see design doc section 9).
- Vivado runs on this machine (owner installs it under their home folder, decided 2026-12-13; no sudo). FPGA board: Real Digital Boolean
  Board (Spartan-7 XC7S50).
- Plain language in explanations.
- **Failed downloads go to the owner (2026-12-14).** If an approved download fails (blocked,
  network error, missing asset), do not work around it: report the exact URL/file and the target
  folder; the owner downloads it manually.
- **Never cut a feature without asking (owner, 2026-12-13).** If an area/routing/timing fix fails,
  first do a wide-scope study of everything that can be changed or optimised while keeping the
  same feature set (synthesis/flow settings, floorplan and macro placement, power grid, cell
  choices, RTL restructuring, encodings, sharing logic, clocking, etc.). Then report the options,
  their measured or estimated gains, risks and trade-offs to the owner. Only the owner decides
  whether any feature is cut or reduced (e.g. FIFO depth, port count).

## Rules of the road
- RTL in `src/` must be vendor-neutral, synthesizable Verilog-2005/SystemVerilog subset that
  Yosys and Icarus accept. No `initial` values, no FPGA primitives; everything resets from
  `rst_n`. FPGA-only code lives in `fpga/`.
- Every new source file must be added to `info.yaml` `source_files` **and**
  `test/Makefile` `PROJECT_SOURCES`.
- Paths must not contain spaces (cocotb's Makefile breaks).
- Do not edit the "DO NOT CHANGE" part of `src/config.json` except as the
  `ttihp-cmos5l-sram-example` integration requires.
- Commit in small steps with clear messages. Update `docs/STATUS.md` with what changed and
  what's next.

- **Long runs must survive limits and exits (owner, 2026-12-14).** Start every run longer than a
  few minutes with `scripts/detach.sh <name> <command...>`: it runs detached (setsid nohup) at
  normal priority, logs to `runs/<name>.log`, writes `runs/<name>.done` (rc + times) when it ends, and
  appends START/END lines to `runs/INDEX.txt`. New sessions read `runs/INDEX.txt` (main repo and
  each agent worktree) first. A reboot still kills running jobs; relaunch those.

## Common commands
```bash
scripts/setup-tools.sh         # once per machine: all tools into tools/ (parallel, resumable)
source scripts/env.sh          # once per shell
scripts/check-tools.sh         # verify the toolchain
scripts/run-tests.sh           # every test suite, in parallel (NICE=1 when the machine is busy)
python -m pytest model/tests   # golden-model (ISS) + C runtime tests only
make -C test TB=tb_sram TESTS=test_sram   # one cocotb bench (default TB=tb TESTS=test)
make -C test SIM=verilator TB=tb TESTS=test_system WAVES=0   # same bench on Verilator (faster; test/README.md)
SIM=verilator scripts/run-tests.sh   # all suites, cocotb benches on Verilator (SIM=both: on both)
make -C sw build/<name>.elf    # build a C program from sw/tests or sw/examples
make -C fpga/sim                # FPGA wrapper sim (other benches: see fpga/README.md)
fpga/synth_estimate.sh         # Yosys resource estimate for the Boolean Board
scripts/gl-test.sh <netlist.v>  # full-chip cocotb suites on a gate-level netlist (test/README.md)
scripts/eqy.sh <netlist.v>      # formal equivalence RTL vs synthesized netlist (EQY)
scripts/detach.sh <name> <cmd>  # long run that survives limits/exits; results in runs/ (INDEX.txt)
scripts/safe-to-restart.sh     # (local only, not in git) is it safe to restart the PC now?
scripts/arch-test.sh           # riscv-arch-test RV32E on ISS + RTL (setup: verif/arch-test/README.md)
scripts/coverage.sh            # Verilator line/toggle/expression coverage of the regression (report: test/sim_build/coverage/)
scripts/mutation.sh [module]   # mcy mutation testing: kill rate + surviving mutants (results: mutation/RESULTS.txt)
# Vivado (this machine; installed by the owner): vivado -mode batch -source fpga/build.tcl [-tclargs 50]
```
(Extend this list as new flows are added.)

Gotcha: OSS CAD Suite's own `vvp` wrapper forces its bundled Python and breaks cocotb.
`tools/bin/vvp` (made by setup-tools.sh, first on PATH) runs the same binary without that.
