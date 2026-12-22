# Submission checklist

Two separate submissions:

1. **Tiny Tapeout**: the chip itself, through the Tiny Tapeout app, on the IHP shuttle that the
   workflows build for (`TinyTapeout/tt-gds-action@ttihp27a`, PDK `ihp-sg13cmos5l`).
2. **Jane Street protocol emulator ASIC competition**: the entry (repository, write-up, video),
   deadline **2027-01-18 23:59 AoE**
   (<https://blog.janestreet.com/protocol-emulator-asic-competition/>). Read the post again
   for the exact list of what to send and where; this checklist does not replace it.

Plan (from `docs/superpowers/plans/2026-12-11-plan3-stretch-and-finish.md`, Task 8): feature
freeze by **2027-01-12**, then final CI green, tag, forms. Leave a few days of margin: a full
`gds` run takes hours.

Every GitHub action (push, tag push, reading CI, `gh`) needs the owner's explicit permission
each time (`CLAUDE.md`). Steps marked **OWNER** can only be done by the owner.

---

## A. Freeze the design

- [x] **Final chip configuration merged on `main`**: commit `1cd0faa` (owner-approved, SRAMs on
      the right, `RUN_IRDROP_REPORT false`; `docs/STATUS.md`, session 18).
      Check: `git log -1 -- src/` on `main` is `1cd0faa` or a later commit the owner approved.
- [ ] **OWNER decision: IR-drop report.** Either keep `RUN_IRDROP_REPORT false` (IR drop is
      analysed separately: worst 2.77% of VDD, `verif/irdrop/`), or adopt the patched SRAM LEF
      and turn the report back on (needs one more full CI run). Any change to `src/` means
      section B must be redone on the new commit.
- [ ] **Feature freeze** (no RTL change after this point, only docs).
      Check: `git diff <freeze-commit> HEAD -- src/` is empty at the time of the tag.
- [ ] **`info.yaml` source list matches the test Makefile.** Same files in both (the order
      differs: `mt_crc.v` is last in `info.yaml`; leave it, that is the order the passing CI
      build used).
      Check: the `source_files` in `info.yaml` and `PROJECT_SOURCES` in `test/Makefile` list
      the same 15 files, and every `src/*.v` is in both:
      ```bash
      python3 -c "import yaml;print(' '.join(yaml.safe_load(open('info.yaml'))['project']['source_files']))"
      grep -A2 '^PROJECT_SOURCES' test/Makefile
      ls src/*.v
      ```
- [ ] **Full local regression on the frozen commit.**
      Check: `SIM=both scripts/run-tests.sh` ends with every suite PASS (both simulators);
      `make -C formal` and `make -C formal rvfi` pass; `scripts/arch-test.sh` 39/39.

## B. Final CI green (all on the same commit of `main`)

Status: on `1cd0faa`, `gds`, `precheck`, `gl_test` and `viewer` all passed (CI run
49620049692, `docs/STATUS.md`). Every later push to `main` (even docs-only) runs the workflows
again: the commit that gets tagged must be green too.

Push `main` (**OWNER permission**), then wait for all four workflows. Check each on the
repository's Actions page (green tick on that commit), or the badges at the top of README.md.

- [ ] **`gds`, job `gds`**: LibreLane hardening finishes, no errors.
      Check: job green; the run summary shows the routed layout, no DRC/LVS/antenna errors and
      timing met at all corners (setup and hold slack >= 0); utilisation as expected.
- [ ] **`gds`, job `precheck`**: Tiny Tapeout's precheck (DRC, LVS-related checks, pin and
      boundary checks).
      Check: job green; the precheck report lists every check as passed.
- [ ] **`gds`, job `gl_test`**: the cocotb test (`test/test.py`, default bench) on the
      post-layout gate-level netlist.
      Check: job green; the test summary shows PASS.
- [ ] **`gds`, job `viewer`**: the 3D viewer / GDS render page builds.
      Check: job green; the link in the run summary opens the layout.
- [ ] **`docs`**: TT's datasheet build from `info.yaml` + `docs/info.md`.
      Check: job green; the PDF datasheet artifact opens and the "How it works", "How to test",
      "External hardware" sections and the pin table read correctly (tables not cut off).
      Local pre-check (offline, already passing on 2026-12-15):
      `tools/tt-venv/bin/python tools/tt-support-tools/tt_tool.py --project-dir . --pdk ihp-sg13cmos5l --check-docs`
      prints `Documentation check passed successfully.` (The PDF itself needs pandoc and
      typst, which are only in CI.)
- [ ] **`test`**: RTL cocotb test in CI.
      Check: job green; test summary PASS.
- [ ] **`fpga`** (TT's iCE40 bitstream job): informational. An 8x4 design with SRAM macros
      may not fit or may not be supported on the iCE40 FPGA; a red `fpga` job does not block
      the tapeout. Note its state in `docs/STATUS.md`.

## C. Post-layout checks

Done locally on a full local hardening of `main`'s final configuration (2026-12-16,
`docs/STATUS.md`): all **11/11** gate-level suites pass on the post-layout netlist, **EQY
927/927** on the post-layout netlist, LVS/antenna pass, timing met at every corner. Optional
extra: repeat on the CI netlist itself. Download the `gds` run's artifact (the `final/nl/*.nl.v` netlist; **OWNER permission** to read
CI artifacts), then locally:

- [ ] `scripts/eqy.sh <final netlist.v>`: all partitions PASS.
- [ ] `scripts/gl-test.sh <final netlist.v>` (start with `scripts/detach.sh`, it takes hours):
      every full-chip suite PASS.
- [ ] Make sure the write-up (section 5.7) states the post-layout results (11/11 gate-level,
      EQY 927/927) rather than a TODO.

## D. Owner fields and documents

- [ ] **OWNER: `info.yaml` `author`**: replace `OWNER: team member names here` with the real
      names (Tiny Tapeout shows this on the datasheet and website; separate several names with
      commas). Optional: `discord` username.
      Check: `grep -n 'OWNER' info.yaml` prints nothing; `--check-docs` still passes.
- [ ] **OWNER: team names everywhere else**: `README.md` ("Credits and license"),
      `docs/writeup/WRITEUP.md` (the "Team:" line at the top).
      Check: `grep -rn 'OWNER\|TODO(owner)\|owner fills' README.md docs/writeup/WRITEUP.md info.yaml`
      prints nothing.
- [ ] **OWNER: write-up section 9 ("How AI assistance was used") reviewed** and the
      "TODO(owner): confirm or adjust" line removed.
      Check: section 9 says what the owner agrees with; no TODO in it.
- [ ] **Write-up final numbers**: every TODO in `docs/writeup/WRITEUP.md` resolved (routing
      result, timing, post-layout checks, hardware demo), the "Draft of" date updated, and the
      appendix TODO list removed or turned into "Limitations".
      Check: `grep -n 'TODO\|preliminary\|Draft' docs/writeup/WRITEUP.md` shows nothing left
      that should be final.
- [ ] **`docs/info.md` final**: matches the frozen design (register map, pins, I2C rates,
      code sizes).
      Check: re-read against `sw/include/metronome.h` and `src/mt_top.v`; `--check-docs` passes.
- [ ] **Demo video recorded** (`docs/demo/VIDEO_SCRIPT.md`) and uploaded where the competition
      asks; link added to README.md and the write-up.
      Check: the link opens without signing in (private/unlisted as the rules allow).

## E. Tag the release

- [ ] Create an annotated tag on the frozen, CI-green commit:
      `git tag -a v1.0 -m "Metronome: Tiny Tapeout / competition submission"`
      then push it (**OWNER permission**: `git push origin v1.0`).
      Check: `git show v1.0` points at the commit whose four workflows are green;
      the tag is visible on GitHub.

## F. Tiny Tapeout (not needed to enter)

The competition post (read again 2026-12-22) asks only for the repository with a passing Tiny
Tapeout GDS and precheck. It does not ask entrants to submit to a shuttle: about four winning
designs are taped out by the organisers (announcement planned for early February). Buying a slot on
<https://app.tinytapeout.com/> is a separate, optional purchase.

## G. Competition submission (OWNER)

- [ ] **Sign-up form filled in** (linked from the post): the link to the final submission form is
      sent to those who signed up. On 2026-12-22 the submission form was not out yet; check the post
      again in January.
- [ ] **Submission form** by 2027-01-18 23:59 AoE: link to the public, open-source repository (RTL,
      tests, passing GDS/precheck, architecture and programming documentation, toolchain with example
      programs, write-up of the verification approach).
      Check: confirmation received; save a copy or screenshot in a private place.
- [ ] **Use of AI described** in the write-up (section 9): the post asks for this.
- [ ] Demo video or hardware demo: optional ("we'll look at it if you have one").
- [ ] Repository opens in a private browser window, signed out, and the README front page points to
      the write-up, the datasheet and, if made, the video.

## H. After submitting

- [ ] Add a final entry to `docs/STATUS.md`: tag, commit, CI run links, submission
      confirmations (no personal data).
- [ ] Hardware follow-ups (not needed for the deadline): FPGA demo and Pmod B pin finder
      (`fpga/README.md`), demo-board `VERIFY` list (`tools/mtload/README.md`) when the chip
      arrives.
