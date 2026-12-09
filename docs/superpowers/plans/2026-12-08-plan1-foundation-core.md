# Plan 1 — Foundation and Core Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A loadable, C-programmable 4-thread RV32E chip core with a golden Python model, an SPI load/debug port, a GPIO+timebase MMIO block, formal checks and a local area estimate — the base every later plan (timed ports, protocols, physical) builds on.

**Architecture:** Barrel RV32E core (4 threads, fixed round-robin, 4-stage pipeline F/D/X/W, no hazards) with Harvard IHP SRAMs; MMIO with blocking replay; SPI target port oversampled in `clk` for loading and debug. A Python ISS models the same machine cycle-accurately and is compared against RTL instruction by instruction.

**Tech Stack:** Verilog-2005 (Yosys/Icarus/Verilator subset), cocotb 2.1 + pytest, Python 3.14, xPack RISC-V GCC (rv32e/ilp32e), OSS CAD Suite (SymbiYosys, eqy, Verilator), riscv-formal, IHP-Open-PDK (ihp-sg13cmos5l).

**Spec:** `docs/superpowers/specs/2026-12-08-protocol-emulator-design.md`

## Global Constraints

- No system-wide installs, no `sudo`. Tools live in `tools/` (git-ignored) via `scripts/setup-tools.sh`; activate with `source scripts/env.sh`.
- Long-running jobs run under `nice -n 19` and with at most 4 parallel jobs (owner uses the CPU for other work).
- RTL: synthesizable, vendor-neutral; no `initial` blocks in `src/`; every flop that matters resets from `rst_n` (active low, synchronous to `clk`).
- Every new `src/` file is listed in `info.yaml` `source_files` **and** `test/Makefile` `PROJECT_SOURCES`.
- Module prefix `mt_`; top module `tt_um_metronome` (placeholder until the owner's GitHub username is known; rename is a one-line change in `info.yaml`, `src/project.v`, `test/tb.v`).
- Compiler flags: `-march=rv32e_zicsr -mabi=ilp32e -Os -ffreestanding -nostdlib -nostartfiles`, link `-lgcc`.
- Clock target 60 MHz (16.67 ns) for timing checks; SPI SCK ≤ clk/4.
- Git: commit locally after each task with the attribution trailer. GitHub (AryanB-008) only with the owner's explicit permission for each action (CLAUDE.md top-priority rule).
- Update `docs/STATUS.md` at the end of each task.

## Pinned decisions (all tasks rely on these)

**Memory map (core view, byte addresses)**

| Range | What |
|---|---|
| `0x0000_0000` + IMEM size | IMEM, instruction fetch only (loads/stores here → `ERR_ACCESS`) |
| `0x1000_0000` + DMEM size | DMEM, data/stack/.rodata/.data/.bss |
| `0x2000_0000` | `THREAD_ENABLE` (RW, bits 3:0) |
| `0x2000_0010 + 4*h` | `START_PC[h]` (RW) — PC a thread starts at when enabled |
| `0x2000_0100` | `GPIO_OUT` (RW, bits 19:0 → pins, see pin index below) |
| `0x2000_0104` | `GPIO_OE` (RW, bits 7:0 → `uio_oe`) |
| `0x2000_0108` | `GPIO_IN` (RO, bits 19:0, synchronized pin inputs) |
| `0x2000_0200` | `NOW` (RO, 32-bit cycle counter since reset) |
| `0x2000_0204` | `WAIT_UNTIL` (WO, **blocking**: store does not commit until `(int32_t)(NOW - value) >= 0`) |
| `0x2000_1000`… | reserved for timed ports (Plan 2) |

IMEM and DMEM: `RM_IHPSG13_1P_1024x32_c2_bm_bist` each (4 KB) for Plan 1, behind wrappers with an `AW` parameter so a later swap to 2048×32 is a parameter + macro change.

**Pin index (GPIO bit → pad):** bits 0–6 = `uo_out[0..6]`, bits 7–14 = `uio[0..7]`, bits 15–19 = `ui_in[3..7]` (input only). `uo_out[7]` = SPI MISO; `ui_in[0]` SCK, `ui_in[1]` CS_n, `ui_in[2]` MOSI.

**Core rules**
- ISA: RV32E base + `csrrs rd, csr, x0` only for CSRs `cycle` (0xC00), `time` (0xC01), `mhartid` (0xF14). Other CSR forms, `ecall`, and undefined encodings → thread halts with `ERR_ILLEGAL`. `fence` = NOP. `ebreak` → thread halts with `HALT_EBREAK` (normal program end).
- Misaligned load/store or branch/jump target → thread halts with `ERR_MISALIGNED`.
- Status codes per thread (3 bits): 0 RUNNING, 1 HALTED (by debug or reset), 2 HALT_EBREAK, 3 ERR_ILLEGAL, 4 ERR_MISALIGNED, 5 ERR_ACCESS.
- Slot schedule: `slot = cycle_count % 4`; thread `h` fetches in cycles where `slot == h`; its instruction writes back 3 cycles later; next fetch 4 cycles later. A disabled/halted/replaying thread's slot carries a bubble.
- Replay: an MMIO access that is not ready leaves PC unchanged and has no side effect; the thread re-fetches the same PC in its next slot.
- Trace port (under `` `ifdef MT_TRACE ``): `tr_valid, tr_hart[1:0], tr_pc[31:0], tr_insn[31:0], tr_rd[3:0], tr_rd_wdata[31:0], tr_mem_addr[31:0], tr_mem_wmask[3:0], tr_mem_wdata[31:0]`, one pulse per retired (committed) instruction in the W stage. Replayed attempts do not retire.

**Refinements pinned during Task 2 (session 2)** — the ISS implements these; the RTL must match:
- Every architectural effect (register write, DMEM/MMIO write, status change, the `now` value seen by `NOW`, `cycle`/`time` CSRs and `WAIT_UNTIL`) happens in the W cycle = fetch + 3. A change made in cycle c affects fetch decisions from cycle c+1. In the RTL, DMEM loads **and** stores use the SRAM port in the X stage, so the single-port SRAM never sees two requests in the same cycle.
- `cycle` and `time` CSRs both read the one 32-bit `NOW` counter.
- `THREAD_ENABLE` is **write-1-to-start**: a 1 starts that thread at `START_PC[h]` if it is not RUNNING; 0 bits do nothing. Reads return the RUNNING mask. `mt_thread_start` writes `1<<h` (no read-modify-write race).
- A faulting instruction commits nothing; PC stays on it; status = error code; the trace emits one record with **`tr_trap` = 1** (extra trace/`Retire` field, also maps to RVFI `rvfi_trap`). `ebreak` retires normally with PC staying on it.
- Next-PC checks at W: target bit 1 set → `ERR_MISALIGNED`; target outside IMEM → `ERR_ACCESS` (includes falling off the end).
- Data accesses outside DMEM and the 64 KB MMIO window → `ERR_ACCESS`. Unmapped MMIO addresses read 0 and ignore writes. Sub-word MMIO writes merge by byte lanes; a sub-word `WAIT_UNTIL` waits on the value with the unwritten bytes as 0.
- `GPIO_OUT` keeps 20 bits; `GPIO_OE` 8 bits; `GPIO_IN` reads 20 bits.
- Encoders live in `model/metronome/enc.py` (shared by tests and `rgen.py`), not in the test file.

**Refinements pinned during Task 6 (session 2)**
- Debug halt stops fetching at once; an in-flight instruction still completes (≤3 cycles). A thread blocked in `WAIT_UNTIL` halts with PC on the store. An ebreak/fault committing in the same cycle as a halt keeps its status. Run (`DBG_CTRL` bit = 1) restarts any stopped thread from its PC; bit = 0 halts only RUNNING threads (EBREAK/error statuses are kept).
- `DBG_STEP` fetches exactly one instruction of a HALTED thread (a replayed blocking store counts as the step; step again).
- Debug register access borrows regfile read port 1 when D is empty and the write port when W does not write; done pulse the cycle after the grant.
- SPI: MISO changes right after each detected SCK rising edge (so SCK up to clk/4 works); memory written byte by byte; debug registers written as whole words on byte lane 3; added `DBG_ID` at `0x80_0030` = `0x4D54_0001`. IMEM/DMEM access requires no running thread and an empty pipeline.
- GPIO_IN bits 0–6 read back the driven `uo_out[6:0]` (output-only pads).

**SPI load/debug protocol (mode 0, MSB first, CS_n frames)**
- `0x02` WRITE: cmd, addr[23:16], addr[15:8], addr[7:0], then data bytes; words little-endian, address auto-increments by 1 byte.
- `0x03` READ: cmd, 3 address bytes, 1 dummy byte, then MISO streams bytes.
- SPI address space: `0x00_0000` IMEM, `0x40_0000` DMEM, `0x80_0000` debug:
  - `0x80_0000` `DBG_CTRL` (RW): bits 3:0 run mask (1 = run). Write 0 halts all.
  - `0x80_0004` `DBG_STEP` (WO): writing bit h executes exactly one instruction on halted thread h.
  - `0x80_0010 + 4*h` `DBG_PC[h]` (RW while halted).
  - `0x80_0020` `DBG_STATUS` (RO): 3 bits per thread, thread h at bits `3h+2:3h`.
  - `0x80_0100 + 0x40*h + 4*r` `DBG_REG[h][r]` (RW while halted; r = 1..15).
- IMEM/DMEM SPI access only while all threads are halted (else write ignored / read returns 0).

**C runtime:** all threads enter `_start` (crt0) → `sp = __stack_top - 512*mhartid` (4 stacks × **512 B**, not 1 KB: 4×1 KB would fill the whole 4 KB DMEM; link.ld asserts data never overlaps the stacks) → `__mt_start(mhartid)` → the function registered by `mt_thread_start` if any, else weak `hart_main(mhartid)` (default: hart 0 calls `main()`, others return). Return → `ebreak`. `mt_thread_start(h, fn)` stores `fn` in `__mt_entry[h]`, sets `START_PC[h] = _start`, writes `THREAD_ENABLE = 1<<h`. The loader writes a full DMEM image (.data + zeroed .bss), so crt0 copies nothing.

## Review Focus

1. A program that ends (ebreak) on one thread while others keep running — the others' timing must not change. → test in Task 5 (`test_thread_independence`).
2. Debug halt arriving while a thread is replaying a blocking `WAIT_UNTIL` — must halt cleanly, PC still pointing at the store. → Task 6 (`test_halt_during_wait`).
3. SPI frames cut short (CS_n rising mid-byte) — must not corrupt memory or wedge the port. → Task 6 (`test_spi_aborted_frame`).
4. `WAIT_UNTIL` with a time already in the past and across counter wrap. → Task 2 and Task 5 (`test_wait_until_past_and_wrap`, ISS forces `NOW` near `0xFFFF_FFF0`).
5. Writes to x0, loads to x0, and `jal x0` — x0 must stay 0 for every thread. → Task 5 random lockstep (generator biases rd=0) + `test_x0_hardwired`.

---

### Task 1: Local toolchain

**Files:**
- Create: `scripts/setup-tools.sh`, `scripts/env.sh`, `scripts/check-tools.sh`, `tools/.keep` is NOT committed (dir is ignored)
- Modify: `.gitignore` (already ignores `tools/`, `.venv/`)

**Interfaces:**
- Produces: after `source scripts/env.sh`, on `PATH`: `riscv-none-elf-gcc`, `yosys`, `sby`, `eqy`, `verilator`, `iverilog`, `python` (venv with cocotb 2.1.0, pytest 8.4.2, pyelftools); env vars `PDK_ROOT=$REPO/tools/IHP-Open-PDK`, `PDK=ihp-sg13cmos5l`, `RISCV_FORMAL=$REPO/tools/riscv-formal`.

- [ ] **Step 1:** Write `scripts/check-tools.sh`: prints each tool's version, compiles `int main(){return 0;}` with the global compiler flags, exits non-zero on any failure.
- [ ] **Step 2:** Run it before setup. Expected: FAIL (`riscv-none-elf-gcc: not found`).
- [ ] **Step 3:** Write `scripts/setup-tools.sh` (idempotent; downloads into `tools/`): latest OSS CAD Suite linux-x64 tarball; xPack `riscv-none-elf-gcc` linux-x64 tarball; `python3 -m venv tools/venv` + `pip install -r test/requirements.txt pyelftools`; `git clone --depth 1` riscv-formal; sparse clone of IHP-Open-PDK `dev` at the commit used by the ttihp27a precheck (look it up in `TinyTapeout/tt-gds-action` / precheck repo; record it in the script), checking out only `ihp-sg13cmos5l/libs.ref/{sg13cmos5l_stdcell,sg13cmos5l_sram,sg13cmos5l_io}`. `scripts/env.sh` prepends the tool `bin` dirs and sets the env vars.
- [ ] **Step 4:** `nice -n 19 scripts/setup-tools.sh && source scripts/env.sh && scripts/check-tools.sh`. Expected: all versions printed, exit 0.
- [ ] **Step 5:** `make -C test` still passes with the venv's cocotb. Commit.

### Task 2: Python ISS (golden model)

**Files:**
- Create: `model/metronome/__init__.py`, `model/metronome/iss.py`, `model/metronome/decode.py`, `model/tests/test_iss.py`

**Interfaces:**
- Produces:
  - `class Machine(imem_words: int = 1024, dmem_words: int = 1024)` with `load_imem(words: list[int], base: int = 0)`, `load_dmem(...)`, `enable(mask: int)`, `start_pc: list[int]`, `step() -> list[Retire]` (advance one clock), `run(cycles: int) -> list[Retire]`, `status: list[int]`, `regs: list[list[int]]`, `now: int` (settable for tests), `gpio_out: int`, `gpio_oe: int`, `gpio_in: int`.
  - `@dataclass Retire(cycle, hart, pc, insn, rd, rd_wdata, mem_addr, mem_wmask, mem_wdata)` — same fields as the RTL trace port; `rd=0, rd_wdata=0` when nothing written; `mem_wmask=0` when no store.
  - `decode(insn: int) -> Insn` in `decode.py`.
- Cycle model exactly as "Core rules" (fetch at `slot == h`, retire 3 cycles later with `cycle` = retire cycle).

- [ ] **Step 1:** Write tests in `model/tests/test_iss.py`, hand-encoded instruction words (helper `asm.py`-free: a tiny `enc_*` helper set in the test file): `test_addi_add_sub`, `test_branches_all_six`, `test_lui_auipc_jal_jalr`, `test_load_store_byte_half_word_signext`, `test_x0_hardwired`, `test_csr_mhartid_cycle_time`, `test_ebreak_halts_only_that_thread`, `test_illegal_and_misaligned_status`, `test_imem_store_is_access_error`, `test_round_robin_retire_cycles` (4 threads each `addi`; retire cycles are 3,4,5,6,7,8…), `test_wait_until_blocks_then_retires` (retire cycle ≥ value, replays don't retire), `test_wait_until_past_and_wrap` (now = 0xFFFF_FFF0, wait 0x10 → retires ~0x20 cycles later; wait for a past value → retires next slot), `test_gpio_out_oe_in`.
- [ ] **Step 2:** `pytest model/tests -q`. Expected: FAIL (import error).
- [ ] **Step 3:** Implement `decode.py` and `iss.py` per the pinned rules.
- [ ] **Step 4:** `pytest model/tests -q`. Expected: all pass.
- [ ] **Step 5:** Commit.

### Task 3: C runtime, API header, build

**Files:**
- Create: `sw/lib/crt0.S`, `sw/lib/link.ld`, `sw/lib/hart.c` (weak `hart_main`), `sw/include/metronome.h`, `sw/Makefile`, `sw/tests/smoke.c`, `sw/tests/threads.c`, `model/metronome/elf.py`, `model/tests/test_sw.py`

**Interfaces:**
- Consumes: Task 2 `Machine`.
- Produces:
  - `metronome.h`: `#define MT_THREAD_ENABLE`, `MT_START_PC(h)`, `MT_GPIO_OUT`, `MT_GPIO_OE`, `MT_GPIO_IN`, `MT_NOW`, `MT_WAIT_UNTIL` as `volatile uint32_t*`; `static inline uint32_t mt_now(void)`, `mt_wait_until(uint32_t t)`, `mt_hartid(void)`, `mt_thread_start(unsigned h, void (*fn)(void))`, `mt_gpio_write(uint32_t)`, `mt_gpio_read(void)`, `mt_gpio_set_oe(uint32_t)`; `#define MT_F_CLK 60000000u`.
  - `sw/Makefile`: `make -C sw build/<name>.elf build/<name>.imem.hex build/<name>.dmem.hex` for any `sw/tests/<name>.c` or `sw/examples/<name>.c`. Hex = one 32-bit word per line, `$readmemh` compatible, full memory size.
  - `elf.py`: `load_elf(path) -> tuple[list[int], list[int], int]` (imem words, dmem words incl. zeroed .bss, entry).
- `link.ld`: `.text` at 0x0, `.rodata/.data/.bss` at 0x1000_0000, `__stack_top = 0x1000_0000 + 4096`, 4 stacks × 1024 B at the top of DMEM.

- [ ] **Step 1:** Write `model/tests/test_sw.py`: `test_smoke` (builds `smoke.c`, which stores `0x600D` at a global `result` and returns; run on ISS ≤ 20000 cycles; thread 0 status HALT_EBREAK; `result` symbol's DMEM word == 0x600D), `test_threads` (`threads.c` starts 3 more threads via `mt_thread_start`; each writes `hartid+1` into `results[hartid]`; all four non-zero, all ebreak), `test_mul_div_libgcc` (C `*`,`/`,`%` on runtime values → correct).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement runtime, header, Makefile, `elf.py`.
- [ ] **Step 4:** Run. Expected: pass. `riscv-none-elf-size` of smoke < 512 B text.
- [ ] **Step 5:** Commit.

### Task 4: SRAM wrappers and models

**Files:**
- Create: `src/mt_sram.v` (wrapper `mt_sram #(AW=10)`), `src/sram_bb.v` (blackbox for synthesis, `` `ifndef SIM ``), `test/sram_model/` (IHP behavioural core + 1024x32 wrapper copied from the PDK, Apache-2.0 headers kept), `test/test_sram.py`, `test/tb_sram.v`
- Modify: `test/Makefile` (add SRAM model sources + `-DSIM -DFUNCTIONAL` for both RTL and GL), `info.yaml`

**Interfaces:**
- Produces: `module mt_sram #(parameter AW=10) (input clk, input en, input we, input [3:0] wmask, input [AW-1:0] addr, input [31:0] wdata, output [31:0] rdata);` — synchronous read, `rdata` valid the cycle after `en & ~we`; byte mask expands to the macro's bit mask; `A_DLY=1`, BIST tied off.

- [ ] **Step 1:** Write `test/test_sram.py`: `test_write_read_all_masks`, `test_read_latency_one_cycle`, `test_random_1000_ops` against a Python dict.
- [ ] **Step 2:** Run (`make -C test MODULE=test_sram TOPLEVEL=tb_sram`). Expected: FAIL.
- [ ] **Step 3:** Implement the wrapper; check the 1024x32 LEF size in `$PDK_ROOT` and record it in `docs/STATUS.md`.
- [ ] **Step 4:** Run. Expected: pass.
- [ ] **Step 5:** Commit.

### Task 5: Barrel RV32E core

**Files:**
- Create: `src/mt_core.v` (pipeline + thread state), `src/mt_decode.v`, `src/mt_alu.v`, `src/mt_regfile.v` (4×15×32, flops, 2R1W), `src/mt_mmio.v` (THREAD_ENABLE/START_PC/GPIO/NOW/WAIT_UNTIL), `test/tb_core.v` (core + 2×`mt_sram` + `mt_mmio`, `MT_TRACE` on, `$readmemh` preload under `SIM`), `test/test_core.py`, `test/lockstep.py`
- Modify: `info.yaml`, `test/Makefile`

**Interfaces:**
- Consumes: Task 2 ISS, Task 3 builds, Task 4 `mt_sram`.
- Produces:
  - `module mt_core (clk, rst_n, imem_en, imem_addr[AW-1:0], imem_rdata[31:0], dmem_en, dmem_we, dmem_wmask[3:0], dmem_addr[AW-1:0], dmem_wdata[31:0], dmem_rdata[31:0], mmio_valid, mmio_we, mmio_addr[15:0], mmio_wdata[31:0], mmio_wmask[3:0], mmio_rdata[31:0], mmio_ready, run_mask[3:0], start_pc_we[3:0], start_pc_wdata[31:0], dbg_* (Task 6), status[11:0], trace port)`.
  - `mmio_ready=0` → replay. `mt_mmio` drives `run_mask`/`start_pc` writes from `THREAD_ENABLE`/`START_PC`.
  - `lockstep.py`: `async def run_lockstep(dut, elf_or_words, cycles) -> None` — loads the same image into ISS and RTL memories, compares each `tr_valid` record with the ISS `Retire` stream; raises with a diff on the first mismatch.

- [ ] **Step 1:** Write `test/test_core.py`: `test_smoke_lockstep`, `test_threads_lockstep`, `test_mul_div_lockstep` (Task 3 programs), `test_x0_hardwired`, `test_thread_independence` (thread 1 ebreaks early; threads 0/2/3 retire cycles identical to a run where thread 1 never ebreaks, modulo its slots), `test_wait_until_past_and_wrap` (force `NOW` via a `SIM`-only hook to 0xFFFF_FFF0), `test_gpio_pins` (pin index mapping as pinned).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement the core per "Core rules".
- [ ] **Step 4:** Run. Expected: pass. Also `verilator --lint-only -Wall` on `src/` clean (waivers documented inline).
- [ ] **Step 5:** Add `model/rgen.py`: `gen_program(seed: int, n: int) -> list[int]` (random RV32E ALU/branch/load/store/jal sequences, branch targets in range, memory ops into a DMEM window, rd=0 biased 10%, ends with ebreak on all 4 threads) and `test_random_lockstep[seed]` parametrized over 50 seeds (`RANDOM_SEEDS` env overrides). Run; Expected: pass. Commit.

### Task 6: SPI load/debug port + top integration

**Files:**
- Create: `src/mt_spi_dbg.v`, `src/mt_top.v` (core + srams + mmio + spi_dbg + pin mapping), `tools/mtload/mtload.py`, `tools/mtload/backends.py`, `test/test_system.py`, `sw/examples/blink.c`
- Modify: `src/project.v` (`tt_um_metronome` instantiates `mt_top`), `test/tb.v` (top rename), `test/test.py` (replace template test), `info.yaml` (title, description, pinout names, `clock_hz: 60000000`, top_module), `test/Makefile`

Note: `tools/mtload/` is committed (it is our code); add `!tools/mtload/` to `.gitignore` after the `tools/` line.

**Interfaces:**
- Consumes: Task 5 core `dbg_*` ports: `dbg_halt_req[3:0]` (= ~run mask from SPI), `dbg_step[3:0]` pulse, `dbg_pc_we[3:0]`, `dbg_pc_wdata`, `dbg_reg_we`, `dbg_reg_hart[1:0]`, `dbg_reg_idx[3:0]`, `dbg_reg_wdata`, `dbg_reg_rdata`, `dbg_pc_rdata[127:0]`.
- Produces:
  - `mtload.py`: `class Loader(backend)` with `write(addr: int, data: bytes)`, `read(addr: int, n: int) -> bytes`, `load_elf(path)`, `run(mask=0xF)`, `halt()`, `status() -> list[int]`, `read_reg(h, r)`, `read_pc(h)`; CLI `python -m mtload --backend {sim,fpga-uart,rp2350} prog.elf`.
  - `backends.py`: `SimBackend(dut)` (cocotb bit-banged SPI, SCK = clk/8), `FpgaUartBackend(port)` stub with the byte framing documented (implemented in Plan 3 with the FPGA bridge).

- [ ] **Step 1:** Write `test/test_system.py`: `test_spi_write_read_imem_dmem`, `test_spi_read_status_after_reset` (all HALTED), `test_load_and_run_smoke` (load ELF over SPI, run, poll status → HALT_EBREAK, read `result` over SPI == 0x600D), `test_halt_step_read_regs`, `test_halt_during_wait` (thread blocked in WAIT_UNTIL, halt, PC == the store's PC, resume completes), `test_spi_aborted_frame` (CS_n up after 13 bits; next frame works; memory unchanged), `test_blink_timing` (`blink.c` toggles `uo_out[0]` every 600 cycles via `mt_wait_until`; measured edges exactly 600 cycles apart).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement `mt_spi_dbg.v` (2-flop synchronizers on SCK/CS_n/MOSI, edge detect, byte assembler, command FSM), `mt_top.v`, loader.
- [ ] **Step 4:** Run. Expected: pass; template `test/test.py` replaced by a reset/pin sanity test.
- [ ] **Step 5:** Update `docs/info.md` (how to load and run) and commit.

### Task 7: Formal checks

**Files:**
- Create: `formal/core_rvfi/` (riscv-formal config + wrapper exposing RVFI for one thread), `formal/isolation.sby` + `formal/isolation.sv`, `formal/spi_dbg.sby` + `formal/spi_dbg.sv`, `formal/mmio.sby`, `formal/Makefile`
- Modify: `src/mt_core.v` (add `` `ifdef RISCV_FORMAL `` RVFI outputs: `rvfi_valid, rvfi_order, rvfi_insn, rvfi_trap, rvfi_halt, rvfi_intr=0, rvfi_mode=3, rvfi_ixl=1, rvfi_rs1_addr/rdata, rvfi_rs2_addr/rdata, rvfi_rd_addr/wdata, rvfi_pc_rdata/wdata, rvfi_mem_addr/rmask/wmask/rdata/wdata`)

**Interfaces:**
- Consumes: Task 5 core, Task 6 `mt_spi_dbg`.
- Produces: `make -C formal` runs all jobs; each prints PASS.

- [ ] **Step 1:** riscv-formal: generate checks for `rv32e` with `nret=1`, filtering RVFI to thread 0 while threads 1–3 run unconstrained instruction streams; depth per riscv-formal defaults (insn checks, reg, pc_fwd/bwd, causal, liveness where supported). Run; fix failures. Expected: all checks PASS.
- [ ] **Step 2:** `isolation.sv`: assert that a register write by thread h only changes `regfile[h][*]` and that thread h's PC changes only in its own W slot (BMC depth 24 + k-induction). Run. Expected: PASS.
- [ ] **Step 3:** `spi_dbg.sv`: assert no memory write strobe without a completed byte; frame abort (CS_n high) returns FSM to idle within 3 cycles; memory writes only while all halted. Run. Expected: PASS.
- [ ] **Step 4:** `mmio.sby`: `WAIT_UNTIL` ready iff `(int32_t)(now - value) >= 0`; GPIO_OE only affects bits 7:0. Run. Expected: PASS.
- [ ] **Step 5:** Commit; add a "Formal" section to `docs/STATUS.md` with job names and depths.

### Task 8: Area, timing estimate, physical config, local hardening attempt

**Files:**
- Create: `scripts/synth-area.sh` (Yosys synth to `sg13cmos5l_stdcell` typ liberty, prints cell area by module and total vs. die area), `scripts/harden-local.sh` (only if Step 3 succeeds)
- Modify: `src/config.json` (MACROS for IMEM/DMEM, `PDN_MACRO_CONNECTIONS`, PDN stripe values, `meta.substituting_steps` per `ttihp-cmos5l-sram-example`), add `librelane_plugin_sram_pdn.py`, `odb_stripes.py`, `src/pdn_cfg.tcl` from the example (Apache-2.0)

- [ ] **Step 1:** Run `scripts/synth-area.sh`. Expected: report printed; record logic area, SRAM area and % of the 1724×710 µm die in `docs/STATUS.md`. Target: core+mmio+spi ≤ 25% of die, leaving ≥ 50% for timed ports.
- [ ] **Step 2:** Run OpenSTA (from OSS CAD Suite, if present) or Yosys `sta` on the synthesized netlist at 16.67 ns with the typ liberty; record worst path.
- [ ] **Step 3:** Try local LibreLane without sudo: `micromamba` (static binary in `tools/`) environment with OpenROAD/KLayout/Magic/Netgen from litex-hub conda channels + `pip install librelane` at the version ttihp27a pins. If the template flow runs to GDS with the SRAM config: commit `harden-local.sh` and record precheck-equivalent results. If not after a bounded attempt (~2 h), record why in `docs/STATUS.md` and defer to GitHub Actions when the owner publishes the repo.
- [ ] **Step 4:** Commit.

---

## Self-review notes
- Spec §5.1, 5.2, 5.4 (GPIO part), 5.5, 5.6, §6 (runtime, header, loader), §8, §9 layers 1–5, 9 (partly via Task 8), 11 (partly) are covered here.
- Deferred to Plan 2 (timed ports): spec §5.3, pin mux beyond GPIO, open-drain, port C API, UART/SPI/I2C examples, sigrok-decoded system tests, coverage, mutation (mcy), eqy.
- Deferred to Plan 3 (physical + FPGA + polish): full GDS/precheck, GL sim, ngspice, Magic checks, Boolean Board wrapper + UART→SPI bridge, write-up.
