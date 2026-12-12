# Metronome: a protocol emulator you program in C

Write-up for the Jane Street protocol emulator ASIC competition. Draft of 2026-12-11.

Target: IHP SG13CMOS5L through Tiny Tapeout, 8x4 tiles. Repository layout and commands:
`CLAUDE.md`. Datasheet: `docs/info.md`. Design doc: `docs/superpowers/specs/`.

Conventions in this document: every number has its source in brackets, either a file or a
commit hash (`git show <hash>` prints the measurement in the commit message). Anything not
measured yet is marked **TODO**.

Team: TODO (owner fills in names).

---

## 1. The problem, and our approach

A protocol emulator has to put bits on pins at exactly the right time, and it has to be
reprogrammable after fabrication for protocols nobody thought of at design time. The usual
answers each have a cost:

- **Fixed protocol blocks** (a UART block, an I2C block) are exact but cannot learn new
  protocols.
- **A CPU bit-banging pins** is flexible, but its timing depends on how many instructions the
  compiler emitted. Change the compiler flags and the baud rate moves.
- **A small dedicated state-machine engine** (the RP2040 PIO, or a microcoded lane next to a
  CPU) is both exact and flexible, but the user has to learn and write a second, low-level
  instruction set for the timing-critical part.

Metronome tries a fourth option, borrowed from XMOS "timed ports": **hardware owns timing, C
owns logic.** The user writes only C, compiled by a stock RISC-V GCC. The C code says *what*
goes on a pin and *at which clock cycle* (or with which bit period). A generic timed port
then does it on exactly that cycle, however fast or slow the C code ran, as long as the C code
was early. When the code is late, the action happens on the next cycle and a sticky `LATE`
flag is set, so a missed deadline is never silent.

Two decisions follow from this:

1. **Only C.** There is no microcode and no assembly for users. The only assembly file in the
   repository is the 4-thread start-up code `sw/lib/crt0.S`. (The owner is fluent in C and
   not in assembly; this was the first design decision, `docs/STATUS.md`, session 1.)
2. **No protocol-specific hardware.** The ports shift, time, and compute CRCs. They do not
   know what a UART is. This is written as an anti-goal in the design doc (section 2), and the
   three protocols below are each a C file in `sw/lib/`.

## 2. Architecture

```
                 +-------------------------- Metronome ----------------------------+
 SPI load/debug  |  +----------+    +------------------------------+   +--------+ |
 SCK,CS_n,MOSI ->|  | SPI      |--->| Barrel RV32E core            |<->|  DMEM  | |
 MISO <----------|  | target + |    | 4 threads, fixed round robin |   |  4 KB  | |
                 |  | debug    |    | F | D | X | W, no hazards    |   +--------+ |
                 |  +----+-----+    +---+----------------+---------+              |
                 |       |      +-------v--+       MMIO  | blocking loads/stores  |
                 |       +----->|  IMEM    |             v                        |
                 |              |  4 KB    |   +-----------------------------+    |
                 |              +----------+   | Timed ports P0..P3          |    |
                 |   NOW (32-bit cycle count)->| shifter, FIFOs 4+4 words,   |    |
                 |                             | START_AT, OUT_AT, WAIT, CRC |    |
                 |                             +--------------+--------------+    |
                 |                             +--------------v--------------+    |
                 |                             | Pin mux, open-drain, GPIO,  |    |
                 |                             | registered pads             |    |
                 |                             +--------------+--------------+    |
                 +--------------------------------------------+-------------------+
                                    20 protocol pins (5 in, 7 out, 8 bidirectional)
```

### 2.1 Barrel RV32E core

RV32E (16 registers) plus the counter CSRs and `mhartid`, machine mode only, no interrupts
(`src/mt_core.v`, `mt_decode.v`, `mt_alu.v`, `mt_regfile.v`). Four hardware threads issue in
a fixed round-robin order, one instruction per clock, so each thread issues every 4th clock:
15 MIPS per thread at 60 MHz. Because a thread's next instruction is fetched only after its
previous one has written back, the pipeline (F/D/X/W) needs **no forwarding, no hazard logic
and no branch prediction**. Each stage holds a different thread, so the single-port IMEM sees
one fetch per cycle and the single-port DMEM at most one access per cycle.

Threads replace interrupts. A memory-mapped access that cannot complete yet (TX FIFO full, RX
FIFO empty, `WAIT_UNTIL` not reached, `EVENT_TIME` not fired) does not commit; the thread
replays it in its next slot. Only that thread stops. The other three keep their exact timing,
because an idle slot is never given to another thread. This is what lets four protocols run
side by side without disturbing each other's timing (section 4.4 measures it).

### 2.2 Timed ports

Four identical ports (`src/mt_port.v`, `mt_ports.v`), each with:

- a shifter of 1 to 32 bits per word, LSB or MSB first, bit period P = 2 to 65535 clocks;
- 4-word TX and RX FIFOs; queued words leave back to back with no gap;
- an optional clock output with CPOL/CPHA (SPI modes 0 to 3);
- `START_AT T`: the next transfer's first bit starts at cycle T;
- `OUT_AT T`: from cycle T the out pin rests at a given level;
- `WAIT`: a pin watcher (low, high, rising, falling, optional timeout); `EVENT_TIME` returns
  the exact cycle the condition held;
- open-drain output;
- a CRC unit (width 1 to 32, normal or reflected, fed by the bits shifted out or in;
  `src/mt_crc.v`).

The register map is in `docs/info.md` and in Plan 2's pinned decisions
(`docs/superpowers/plans/2026-12-10-plan2-timed-ports.md`). The exact rules:

```
time rule:   a command for time T acts on the first cycle c with (int32)(c - T) >= 0;
             if T has already passed when the store commits: next cycle, LATE = 1

transfer starting at t0, bit period P:
   cycle:   t0        t0+P/2     t0+P      t0+3P/2    t0+2P  ...
   out:     |<-- bit 0 -------->|<-- bit 1 -------->|<-- bit 2 ...
   in:               ^sample 0            ^sample 1
   clk:     leading   trailing  leading   trailing         (CPOL/CPHA choose which edge
                                                            carries data: SPI modes 0-3)
pads: every pin changes one clock after its internal time (registered pads)
```

### 2.3 Pin mux and GPIO

20 protocol pins: `uo_out[6:0]` (out), `uio[7:0]` (bidirectional), `ui_in[7:3]` (in)
(`src/mt_pinmux.v`). Any port can read any pin and drive any output-capable pin. A pin a port
claims follows the port; other pins follow the `GPIO_OUT`/`GPIO_OE` registers. Two ports
claiming one pin: the lower port number wins. An open-drain pin only drives 0 or releases;
it never drives 1. Both properties are proven formally (section 5.4). The mux output is
registered before the pads, which cut the slow-corner critical path from -4.56 ns to
-1.97 ns before layout [db5bea5].

### 2.4 CRC

One CRC unit per port, one bit per clock, any width 1 to 32. In reflected mode (USB,
Ethernet) the POLY register holds the polynomial already bit-reversed, and the C function
`mt_crc_config` reverses it, so the hardware needs no reversal network; this cut the unit
from 11150 to 8413 um^2 [847fe7f]. The final XOR is done in C. The Python model checks the
published check values of CRC-5/USB, CRC-8/SMBUS, CRC-15/CAN, CRC-16/USB, CRC-16/XMODEM and
CRC-32 (CRC-32 also against `zlib`) [977e30a].

### 2.5 SPI load and debug port

`src/mt_spi_dbg.v`: an SPI target (mode 0) on `ui_in[2:0]` / `uo_out[7]`. Its pins are
synchronized into the core clock, so there is only one clock domain (SCK at most clk/4).
WRITE (`0x02`) and READ (`0x03`) frames with a 24-bit address reach IMEM, DMEM and debug
registers: run/halt per thread, single step, PC and register read/write of a stopped thread,
per-thread status (running, halted, ebreak, illegal instruction, misaligned, access error),
and an ID word `0x4D540001`. The Python loader `tools/mtload` turns an ELF into these frames
and has three backends: cocotb simulation, the FPGA's UART-to-SPI bridge, and (not written
yet, TODO) the Tiny Tapeout demo board's RP2350.

## 3. Programming model

A program is ordinary C. `sw/include/metronome.h` is a header of static inline functions over
volatile registers; no compiler changes. Each hardware thread gets its own 512-byte stack from
`crt0.S` and a function to run.

**Exact timing without counting instructions** (`sw/examples/blink.c`):

```c
int main(void) {
    uint32_t t = mt_now() + 100, level = 0;
    for (;;) {
        mt_wait_until(t);        /* this thread stops until cycle t, the others keep running */
        level ^= 1u;
        mt_gpio_write(level);
        t += 600;                /* 50 kHz square wave at 60 MHz, whatever -O level */
    }
}
```

**A UART transmitter is one port configuration and one store per byte:**

```c
mt_port_setup(0, MT_CFG_PINS(MT_PIN_UO(0), MT_PIN_NONE, MT_PIN_NONE) |
                 MT_CFG_LSB_FIRST | MT_CFG_IDLE_HIGH, uart_period(115200), 10);
mt_port_put(0, 0x200u | ('A' << 1));       /* start bit 0, 8 data bits, stop bit 1 */
```

**A receiver timestamps the edge in hardware and schedules the samples from it**
(`sw/lib/uart.c`): the port's `WAIT` watcher records the exact cycle E of the start bit's
falling edge; the C code then writes `START_AT(E + P)` and the port samples every data bit at
its middle. The C code only has to be faster than one bit time, not exact.

**SPI chip select on an exact cycle** (`sw/lib/spi.c`): CS# can be a second port whose
`OUT_AT` drops the line at cycle T, with the first SCK edge started by `START_AT(T + P)`, so
the CS#-to-clock setup time is set by hardware, not by the compiler.

**I2C from two generic ports** (`sw/lib/i2c.c`): one port shifts the SCL waveform as data
(a pattern of sub-bits); a second port shifts SDA, started by `START_AT` a fixed number of
cycles later, so every SDA change falls inside SCL low. START, repeated START and STOP are
`OUT_AT` level changes on exact cycles. Both ports are open-drain and read their pins back,
so another driver or a slave holding SCL low is detected.

**Four protocols on four threads** (`sw/examples/all_four.c`, condensed):

```c
static void uart_main(void)  { /* banner, then echo 8 bytes     */ }
static void spi_main(void)   { /* JEDEC ID, page program, read  */ }
static void i2c_main(void)   { /* EEPROM page write, read back  */ }
static void blink_main(void) { /* toggle uio[4] every N cycles  */ }

int main(void) {
    t_start = mt_now() + 2000;              /* common start cycle */
    mt_thread_start(1, spi_main);
    mt_thread_start(2, i2c_main);
    mt_thread_start(3, blink_main);
    uart_main();
}
```

## 4. Protocols demonstrated

All results below are from RTL simulation of the whole chip (`tt_um_metronome_protocol_emu`
with the IHP SRAM behavioural models), with the C program loaded through the SPI load port
by `tools/mtload`, exactly as on silicon. Each wire is checked by **two independent oracles**:
a cocotb device model acting as the far end (`test/models/`), and **sigrok**'s own protocol
decoders run on a per-cycle recording of the pads (`test/sigrok_decode.py`). Neither oracle
shares code with the chip, the ISS or the C drivers.

Gate-level simulation of the same tests: **TODO** (needs a passing chip build). Hardware:
**TODO** (FPGA build not run yet; silicon in 2027).

### 4.1 UART [08146ce, 2567cf3; `test/test_protocols.py`]

- TX at bit periods P = 2, 3, 16, 23, 29, 30, 37, 41, 64 and 65535 clocks; frame formats 8N1,
  7E1, 8E1, 8O2 and 5N1, each with random text.
- RX + echo with a background receive thread: back-to-back bytes at P = 53, 56, 64; RX on a
  `ui_in` pin; timeouts; framing and parity errors and baud mismatch detected.
- Driver: 5 to 9 data bits, none/even/odd parity, 1 or 2 stop bits.

### 4.2 SPI controller, modes 0 to 3 [20f6a8b, 2567cf3]

`sw/examples/spi_flash.c` against a 25-series SPI NOR flash model: JEDEC ID, write enable,
page program, status polling until the write completes, read back. Tested in all four modes,
each with CS# by GPIO and with CS# by a second port's `OUT_AT` (8 tests, P chosen from 8, 10,
12, 16 clocks). With CS# by port, the test checks that the first SCK edge comes exactly the
programmed number of cycles after CS# falls.

### 4.3 I2C controller, 100 kHz and 400 kHz [954fd9e; `test/test_i2c.py`]

`sw/examples/i2c_eeprom.c` against a 24C02 EEPROM model on a modelled open-drain bus with
pull-ups: probe of a missing address (NACK), page write, acknowledge polling, random read
with repeated START, current-address read, sequential read. The bench also checks that no
pad ever drives a 1 on the bus, and measures tLOW, tHIGH, tHD;STA, tSU;STA, tSU;STO, data
setup and hold on the recording against the minimums of the I2C specification (UM10204
table 10) at both 100 kHz and 400 kHz. A slave that holds SCL low (clock stretching) is
detected and reported; following it is not supported yet (section 8).

### 4.4 Four protocols at once, with identical timing [e2d6cd4; `test/test_all_four.py`]

UART (TX + RX on port 0), SPI flash (port 1, CS# by GPIO), I2C EEPROM (ports 2 and 3) and a
blink (GPIO) run on four threads from a common start cycle. The test checks each protocol's
results, device models and sigrok decodes, then **runs each protocol alone** and requires
every one of its pin changes to happen **at the same picosecond** as with all four running:
143 UART, 874 SPI, 518 I2C and 41 blink pin changes, all identical. Negative control:
delaying the blink by 4 cycles only when thread 2 runs is caught. (A 2-cycle delay is not
visible at all, because a thread issues every 4th cycle and `mt_wait_until` resolves to the
thread's slot.)

Building this demo found a real driver bug: the UART receiver armed its next start-bit
watcher after the stop-bit sample, about P/2 late at P = 64, and the error accumulated until
byte 5 was off by a bit. Fixed by arming during data bit 7 [e2d6cd4].

The demo uses 3960 of 4096 bytes of IMEM [e2d6cd4]. Fitting it took code-size work in the
drivers (no division in `i2c.c`, one shared transfer body, one shared `mt_port_setup`), which
is a real limit of a 4 KB instruction memory (section 8).

## 5. Verification methodology

The aim was that a bug must get past several **independent** checks to reach silicon. The
reference for every behaviour is a cycle-accurate Python ISS written first
(`model/metronome/iss.py`, `ports.py`, `crc.py`); the RTL is then built to match it.

```mermaid
flowchart LR
  spec[Plan rules<br/>exact cycles] --> iss[Python ISS]
  spec --> gpu[GPU ISS<br/>PyTorch, written separately]
  spec --> rtl[RTL]
  spec --> fml[Formal shadow models]
  iss <-->|0 disagreements<br/>12,000 programs| gpu
  iss <-->|lockstep: every instruction,<br/>every pad, every cycle| rtl
  fml -->|BMC + unbounded proof| rtl
  rtl --> pads[Pad waveforms]
  pads --> dev[cocotb device models]
  pads --> sig[sigrok decoders]
```

### 5.1 ISS lockstep, every pad every cycle

`test/lockstep.py` runs the RTL and the ISS on the same program and compares every retired
instruction (PC, instruction, destination register and value, memory address, mask and data,
trap flag) and, since the ports were added, **the value and output enable of every pad in
every cycle** [7d79a63]. The run continues after the threads stop until every port is idle,
so waveforms scheduled late with `START_AT` are compared too [b3556a1].

- 20 hand-written port programs plus the directed core tests (`test/test_core.py`,
  `test_core_ports.py`).
- Random programs: `model/metronome/rgen.py` builds per-thread programs from "atoms" so that
  branches never land inside loops or wait pairs and every program terminates.
  - core only: 2000/2000 pass [9f3e9f3];
  - with timed ports (configure, transfers with exact RX pops incl. overflow, START_AT,
    OUT_AT incl. late, STATUS, WAIT with timeout, CRC, changing input pins): 3000/3000
    (seeds 0 to 2999) and 6000/6000 (seeds 10000 to 15999) [b3556a1], plus 600/600 programs
    from the GPU-oriented generator `rgen_ports.py` (`docs/STATUS.md`).
  No RTL/ISS mismatch was found in these random runs. They did find a harness race (cocotb
  applies an input write after the callback, giving 14 false mismatches in the first 3000
  seeds), fixed in the harness [b3556a1].

Bugs found earlier by the directed lockstep tests: a TX FIFO word pushed in the same cycle a
transfer started was sent twice [bfd1dc6]; the ISS did not model that `GPIO_IN` bits 0..6
read back the output pins [7d79a63]; an SPI read missed a cycle of SRAM latency, and a debug
register read finished one cycle late (`docs/STATUS.md`, session 2).

### 5.2 An independent second model on the GPU

`model/metronome/gpu_iss.py` is a second ISS written separately in PyTorch, vectorised over
thousands of programs at once, including the timed ports, pin mux, CRC and registered pads.
It exists so that the Python ISS is not the only judge (a bug shared by RTL and ISS would
pass lockstep), and to move fuzzing load from the CPU to the GPU.

- Core: 100,000 random programs on the GPU; 2000 cross-checked against the Python ISS, 0
  disagreements on final state; a greedy set cover picks 7 seeds that cover all 215 observed
  behaviour features, and those run in RTL lockstep on every regression [a5b95ff].
- Ports: 100,000 programs x 6000 cycles in 320 s; 10,000 cross-checked against the Python
  ISS with **0 disagreements** on registers, PCs, status, DMEM, GPIO, every port's state and
  a hash of every pad in every cycle; 2 seeds cover all 135 port features [fbaeb48].

This cross-check found one real specification gap: if software changes PERIOD while a WAIT
with a timeout is armed, the ISS fixed the deadline at the WAIT while the RTL reloaded its
counter from the new PERIOD. Both readings fit the written rule. The decision was to make it
a documented software rule ("do not change PERIOD while a timed WAIT is armed") rather than
add hardware [59c414d]. The formal port model found the same gap independently.

### 5.3 Device models and sigrok as third-party oracles

The cocotb device models (UART, SPI NOR flash in modes 0 to 3, I2C EEPROM with a wired-AND
bus that flags any pad driving 1) are themselves tested against a bit-banged Python
controller, including error cases such as wrong SPI mode, aborted I2C writes and clock
stretching [af74e07]. The sigrok path is tested on hand-built waveforms with known content
before being trusted on the chip [7c2ef47]. sigrok-cli 0.7.2 is used unmodified.

### 5.4 Formal verification

All with SymbiYosys (`formal/`, `make -C formal`, `make -C formal rvfi`).

- **riscv-formal: 44/44 checks pass** on `mt_core` [f1c74a1]: thread 0 against the RV32I
  specification while threads 1 to 3, memory data, MMIO readiness and debug inputs are
  unconstrained. Assumptions are written down in `formal/core_rvfi/wrapper.sv` (RV32E
  registers only; jumps outside IMEM excluded because they fault by design and are covered
  by lockstep). riscv-formal found one bug, in our RVFI adapter (operands not reported on
  traps), not in the core [11f8c91].
- **Property proofs**, each BMC plus an unbounded proof (PDR / k-induction portfolio):
  thread isolation, SPI debug port, MMIO, CRC against a reference written differently (33-bit
  generator, per-bit loops) [f3dbe28], and register file in SRAM equal to the flop register
  file [11f8c91].
- **Timed port** (`formal/port.sby`, [d9b243d]): a shadow model written from the ISS rules,
  tied to the RTL by assertions: OUT_AT changes the pin exactly at T (or the next cycle with
  LATE when T had passed); an armed START_AT never starts early; FIFO counts and pointers,
  and a symbolic tracked word that proves no loss, no duplicate and order; bit timing with no
  gaps and pin changes only at bit boundaries; WAIT returns the true event cycle; timeouts.
  21 cover statements show each property is reachable.
- **Pin mux** (`formal/pinmux.sby`): at most one driver per pad with the lower port winning;
  open-drain pins never drive 1; unclaimed pads follow GPIO; 61 covers [d9b243d].
- Formal found two specification corners, not RTL bugs: the PERIOD-during-WAIT case above,
  and an OUT_AT with T exactly 2^31 - 1 cycles in the past, which both RTL and ISS treat as
  2^31 cycles in the future. The latter is documented as excluded [d9b243d].

### 5.5 Do the checks catch bugs? Bug injection and mutation

- Port formal: `formal/port_mutants.sh` injects 11 realistic bugs into `mt_port.v` (OUT_AT one
  cycle early, TX push accepted when full, RX sample one cycle late, timeout one cycle early,
  ...). **11/11 were killed** by BMC (output of `formal/port_mutants.sh` in the formal
  branch's work folder; the summary file is git-ignored, so: TODO re-run on main and record
  the output in a commit).
- Pin mux formal: 4 injected bugs, all caught (`docs/STATUS.md`, agent E, [af4e108]).
- Hand mutation early in the project: ISS tests caught 4/4 injected bugs [93c8d99]; RTL
  lockstep caught 6/6 [9f3e9f3].
- **mcy mutation campaign: partial, not merged (TODO).** On the work branch [8ff5b1a,
  `mutation/results-wip.txt`]: `mt_pinmux`, 199 mutants: 47 killed (23.6%) by the directed
  port tests alone; **157 killed (78.9%)** once 5 random port programs were added to the
  kill suite; of the 42 survivors, 8 were proved equivalent and the rest cluster on pin/port
  combinations no test uses (two ports claiming one pin, open-drain on specific uio pins).
  `mt_alu`: 9/9 killed in a 10-mutant trial. `mt_port`, `mt_core`, `mt_decode`: TODO.

### 5.6 Coverage

Verilator line/toggle/expression coverage of the cocotb regression (`scripts/coverage.sh`).
**Preliminary, on the unmerged branch, measured before the random port programs were added
(TODO: re-run on main):** line 98.2%, toggle 78.9%, expression 94.0% over all modules;
`mt_port` 94.1% line (STATUS write-to-clear and RX overflow never hit in the directed suite),
`mt_ports` toggle 51.7% (ports 2 and 3 never configured in the directed suite) [8ff5b1a]. The
random port programs added afterwards target exactly these gaps (they cover RX overflow,
STATUS W1C and all four ports [b3556a1]); the new coverage number is TODO.

Functional coverage comes from the GPU runs: 215 core features and 135 port features, every
one hit [a5b95ff, fbaeb48].

### 5.7 Not done yet

RISC-V architectural tests (riscv-arch-test), RTL-vs-netlist equivalence (eqy), gate-level
simulation, ngspice checks of I2C rise times, and every hardware test: **TODO**.

## 6. Physical design

Die 1724.16 x 710.64 um (8x4 tiles); pins on the top edge. IMEM and DMEM are two IHP
`RM_IHPSG13_1P_1024x32` macros, about 23% of the die (`docs/STATUS.md`). Power integration of
the macros follows TinyTapeout's `ttihp-cmos5l-sram-example` (PDN stripes matched to the
macros' power columns, `librelane_plugin_sram_pdn.py`) [07ae1dd].

### 6.1 The area journey

| Step | Result | Source |
|---|---|---|
| Register file in two IHP 2P_64x32 SRAM macros instead of flops | logic + SRAM 45% -> 38% of die (synthesis estimate) | [11f8c91] |
| First CI chip build with 4 SRAM macros | failed OpenROAD's power-grid check (PSM-0069) at the IR-drop step; the 2P macros had the most shorted-shape warnings | [31faf81] |
| Register file back to flops; only the two proven 1P macros | 44.9% of die; slow corner meets 74 MHz before layout | [31faf81] |
| Four timed ports added, pads registered | 67.1% of die by synthesis (logic 44.2%, SRAM 22.9%) | [db5bea5] |
| CI chip build #3 | **failed placement at 90.9% utilization** | [177caca] |
| Area fix (owner's choice from a measured sweep) | **~66% estimated** | [bc69a42] |

Synthesis numbers underestimated the real flow badly. The diagnosis of build #3 from its logs
[177caca]: LibreLane's synthesis gave 679,352 um^2 against ~541k in our own script, because
the default strategy "DELAY 4" ends with ABC buffering (11,487 buffers, ~94k um^2); every
flop maps to a reset flop with its reset tied high, one tie cell each (5,220 cells, ~38k);
placement repair added 20k, clock tree 24k, and hold repair 5,773 delay cells (~94k). Most
hold violations were only about -0.035 ns, caused by a 0.25 ns clock uncertainty that also
applies to hold plus a 0.1 ns hold margin. The worst hold path was into an SRAM data input
(-0.705 ns).

To choose a fix without a 40-minute CI run per try, `scripts/place-estimate.sh` reproduces the
flow locally (LibreLane's own synthesis script, then floorplan, placement, repair, clock tree
and timing repair in a local OpenROAD), calibrated on build #3 (its synthesis matches CI
exactly; its movable area is within +5% of CI) [11b8703]. A sweep of 37 configurations
[5254db5] showed:

| Configuration | Utilization | Setup slack typ / slow (ns) |
|---|---|---|
| CI settings (DELAY 4) | 89.0% | +7.84 / +2.76 |
| AREA 2 synthesis | 77.3% | +5.75 / -0.38 |
| AREA 2 + uncertainty 0.15 + hold margin 0.05 (**chosen**) | 66.4% | +5.94 / -0.13 |
| AREA 2 + uncertainty 0.10 | 66.4% | +6.05 / +0.02 |
| DELAY 4 + register file in SRAM | 63.4% | +6.96 / +1.10 |

The owner chose AREA 2 with 0.15 ns clock uncertainty and a 0.05 ns hold margin [bc69a42]:
estimated ~66% utilization, 60 MHz at the typical corner and about 59.5 MHz at the slow
corner. RTL alternatives (FIFO depth 2, three ports, a shared tie cell) were measured but not
needed, so the design keeps four ports with 4-word FIFOs.

Confirmation by a CI chip build, precheck, final timing and IR drop: **TODO**.

### 6.2 SRAM power findings

- The 2P_64x32 macros, which TinyTapeout's example does not use, failed the power-grid
  connectivity check in CI [31faf81]. We did not debug the macro further; we went back to
  flops for the register file and kept only the 1P macros whose power hookup the example has
  proven. The SRAM register file remains available (`USE_SRAM=1`) and is formally proven
  equal to the flop version.
- The SRAM data inputs had the worst hold slack (-0.705 ns; SRAM hold time ~0.48 ns), and the
  clock tree adds delay buffers before the SRAM clock pins [177caca].

## 7. FPGA flow

`fpga/` wraps the unchanged chip RTL for the Real Digital Boolean Board (Spartan-7 XC7S50):
block RAM with the same behaviour as the IHP macro wrapper, an MMCM making 60 MHz (50 MHz
option), tristate buffers for `uio`, and a UART-to-SPI bridge so `tools/mtload` loads
programs over the board's USB cable [7141c5e, 33d3207]. Everything is tested in simulation
(blink/smoke/pins/reset loaded through a simulated 1 Mbaud UART with the real loader backend;
the bridge alone; block RAM vs the IHP model in lockstep; the chip's SRAM tests on the block
RAM version). Yosys estimates ~6.4k LUTs (20% of the XC7S50) and 2 RAMB36 [33d3207].

Open: the pin file `fpga/boolean.xdc` was written without the board files and every pin is
marked VERIFY; `build.tcl` refuses to run until the owner checks them. Vivado build, timing
and hardware tests: **TODO**.

## 8. Limitations and future work

- **IMEM is 4 KB.** The four-protocol demo needs 3960 bytes. Adding `memset`/`memcpy` to the
  runtime would allow `-flto`, estimated to save ~700 bytes (`docs/STATUS.md`). A larger IMEM
  macro is a parameter change in `mt_sram.v` but costs area.
- **Port improvements proposed by the driver work** (`docs/STATUS.md`), none built yet:
  - WAIT "start on event": start a transfer at event + P in hardware, so UART RX needs no C
    code inside the first bit time (today RX needs P >= 40, `sw/include/uart.h`);
  - a STATUS bit "WAIT armed, not fired";
  - I2C clock stretching: let the SCL port follow a slave holding SCL low (today only
    detected);
  - START_AT per FIFO word, and a clock duty-cycle setting;
  - set/clear aliases for `GPIO_OUT`/`GPIO_OE`, so threads can share them without
    read-modify-write races (the demo gives each register a single writer thread instead);
  - latch PERIOD for an armed timed WAIT instead of the software rule.
- **Stretch goals from the design doc not done:** target (peripheral) roles with an external
  clock, line coders (NRZI, bit stuffing, Manchester), receive clock recovery, USB low speed,
  10BASE-T, an edge-capture logic-analyzer mode, more example protocols (WS2812, 1-Wire,
  PS/2, SWD, JTAG, CAN). The CRC unit already covers USB and Ethernet CRCs.
- **Not yet verified on hardware**, and gate-level simulation is still TODO.
- The demo board loader backend (RP2350) is not written.

## 9. How AI assistance was used

The competition asks entrants to describe AI use. This project was built with **Claude Code**
(Anthropic's coding agent) as the main engineering assistant. TODO(owner): confirm or adjust
this account of who did what.

**What Claude Code did.** It drafted the design document and the two implementation plans,
and wrote most of the RTL, the Python and GPU models, the C runtime and drivers, the test
benches, the formal harnesses, the scripts and the documentation, including this draft. It
ran the tools (simulation, formal, synthesis, the local place-and-route estimate) and wrote
the measured numbers into commit messages and `docs/STATUS.md`.

**How the work was organised.** A main session planned and reviewed; independent tasks were
given to parallel Claude Code agents, each in its own git worktree and branch (for example:
sigrok tooling, the CRC unit, the device models, the UART/SPI drivers, the I2C driver, port
formal properties, coverage and mutation, the GPU port model, the area sweep, the FPGA
wrapper). Each branch was reviewed (tests pass, no attribution lines) and merged by the main
session. Because the owner switches between accounts, all state lives in the repository
(`CLAUDE.md`, `docs/STATUS.md`, plans), so any new session can continue.

**What the human owner decided.** Recorded in `docs/STATUS.md`, the design doc (section 11)
and commit messages:
- the approach: C only, no assembly or microcode for users (approach A of four considered);
- approval of the design doc and Plan 1 (2026-12-08) and of Plan 2 (2026-12-10);
- the execution model, local-only tool installs, and how much of the machine (CPU, GPU, RAM)
  agents may use;
- the area fix, chosen from the measured sweep [bc69a42];
- every GitHub action needs the owner's explicit permission, one action at a time;
- commits carry only the owner's authorship, with no AI co-author lines. This section is
  where AI use is disclosed instead;
- physical checks only the owner can do: verifying the FPGA pins against the board manual,
  and running Vivado on the owner's laptop.

**Where the AI got things wrong, and what caught it.** These are kept in the history on
purpose:
- A mutation helper planted a deliberate bug (SPI write mask forced to all bytes) and then
  failed to restore it, because it checked `git diff`, which ignores untracked files. The
  bug was committed; the system tests caught it on the next run [1a70fd4]. Mutation scripts
  now back up and restore files explicitly.
- The FPGA pin file was written from memory. It is marked VERIFY on every line and the build
  script refuses to run until a human checks it [33d3207].
- The 14 false lockstep mismatches (section 5.1) came from a timing bug in the test
  harness; it was diagnosed by checking the mismatches against both models before any RTL
  change was made.

The rule we followed in response: trust nothing on one check. Every feature has at least two
independent oracles, and numbers in this write-up are only the ones written down by a tool
run, with their commit.

## 10. How to reproduce

```bash
scripts/setup-tools.sh            # all tools into tools/ (no system installs, no sudo)
source scripts/env.sh
scripts/check-tools.sh
scripts/run-tests.sh              # every suite in parallel: ISS, core and port lockstep,
                                  # random shards, protocols, I2C, all_four, CRC, models, FPGA sim
python -m pytest model/tests      # ISS, C runtime, GPU model cross-check
make -C formal                    # property proofs (BMC + prove)
make -C formal rvfi               # riscv-formal on the core
formal/port_mutants.sh            # 11 injected port bugs, each must fail
python model/gpu_port_fuzz.py --seeds 100000 --batch 50000 --check 10000   # needs a CUDA GPU
scripts/place-estimate.sh out/pe  # local area/timing estimate of the chip build
make -C sw build/all_four.elf     # build a C example
```

Single protocol demos: `make -C test TB=tb TESTS=test_protocols`, `TESTS=test_i2c`,
`TESTS=test_all_four`. The FPGA build: `fpga/README.md`.

## Appendix: TODO list for the final version

- CI chip build after the area fix: utilization, timing at all corners, IR drop, precheck.
- Gate-level simulation of the protocol tests.
- mcy results for `mt_port`, `mt_core`, `mt_decode` (and merge the mutation branch).
- Coverage re-run on main with the random port programs.
- Re-run `formal/port_mutants.sh` on main and record the result in a commit.
- riscv-arch-test, eqy, ngspice checks.
- FPGA: verify pins, Vivado build and timing, hardware demo with a logic analyzer.
- RP2350 demo board backend for `tools/mtload`.
- Team names; owner review of section 9.
