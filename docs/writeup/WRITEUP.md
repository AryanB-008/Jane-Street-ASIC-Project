# Metronome: a protocol emulator you program in C

Write-up for the Jane Street protocol emulator ASIC competition. Draft of 2026-12-12.

Target: IHP SG13CMOS5L through Tiny Tapeout, 8x4 tiles. Repository layout and commands:
`CLAUDE.md`. Datasheet: `docs/info.md`. Design doc: `docs/superpowers/specs/`.

Conventions: every number has its source in brackets, a file or a commit hash (`git show
<hash>` prints the measurement in the commit message). Results from work branches that are
not merged into `main` yet are marked **preliminary** and cite the branch commit. Anything
not measured yet is marked **TODO**.

Team: TODO (owner fills in names).

---

## 1. The problem, and our approach

A protocol emulator has to put bits on pins at exactly the right time, and it has to be
reprogrammable after fabrication for protocols nobody thought of at design time. The usual
answers each have a cost:

- **Fixed protocol blocks** are exact but cannot learn new protocols.
- **A CPU bit-banging pins** is flexible, but its timing depends on what the compiler emitted.
- **A state-machine engine** (RP2040 PIO, a microcoded lane) is exact and flexible, but the
  user must learn a second, low-level instruction set.

Metronome takes a fourth option, borrowed from XMOS "timed ports": **hardware owns timing, C
owns logic.** The user writes only C, compiled by a stock RISC-V GCC. The C code says *what*
goes on a pin and *at which clock cycle* (or with which bit period); a generic timed port does
it on exactly that cycle, however fast the C code ran, as long as it was early. When the code
is late, the action happens on the next cycle and a sticky `LATE` flag is set, so a missed
deadline is never silent.

Two decisions follow:

1. **Only C.** No microcode and no assembly for users. The only assembly file is the 4-thread
   start-up code `sw/lib/crt0.S` (`docs/STATUS.md`, session 1).
2. **No protocol-specific hardware.** The ports shift, time and compute CRCs; they do not
   know what a UART is (design doc, section 2). UART, SPI, I2C, JTAG and SWD are each a C
   file in `sw/lib/`, all running on the same port hardware.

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
                 |                             | START_AT, OUT_AT, WAIT, CRC,|    |
                 |                             | edge capture (sniffer)      |    |
                 |                             +--------------+--------------+    |
                 |                             +--------------v--------------+    |
                 |                             | Pin mux, open-drain, GPIO,  |    |
                 |                             | registered pads             |    |
                 |                             +--------------+--------------+    |
                 +--------------------------------------------+-------------------+
                                    20 protocol pins (5 in, 7 out, 8 bidirectional)
```

### 2.1 Barrel RV32E core

RV32E plus the counter CSRs and `mhartid`, machine mode only, no interrupts (`src/mt_core.v`,
`mt_decode.v`, `mt_alu.v`, `mt_regfile.v`). Four hardware threads issue in a fixed round
robin, one instruction per clock, so each thread issues every 4th clock: 15 MIPS per thread at
60 MHz. A thread's next instruction is fetched only after its previous one has written back,
so the F/D/X/W pipeline needs **no forwarding, no hazard logic and no branch prediction**, and
single-port IMEM and DMEM see at most one access per cycle.

Threads replace interrupts. An MMIO access that cannot complete yet (FIFO full or empty,
`WAIT_UNTIL` not reached) does not commit; the thread replays it in its next slot. The other
threads keep their exact timing, because an idle slot is never given to another thread, so
protocols run side by side without disturbing each other (measured in section 4.7).

### 2.2 Timed ports

Four identical ports (`src/mt_port.v`, `mt_ports.v`), each with:

- a shifter of 1 to 32 bits per word, LSB or MSB first, bit period P = 2 to 65535 clocks;
- 4-word TX and RX FIFOs; queued words leave back to back with no gap;
- an optional clock output with CPOL/CPHA (SPI modes 0 to 3);
- `START_AT T` (next transfer's first bit at cycle T) and `OUT_AT T` (out pin rests at a given
  level from cycle T);
- `WAIT`: a pin watcher (low, high, rising, falling, optional timeout); `EVENT_TIME` returns
  the exact cycle the condition held;
- open-drain output, and a CRC unit (width 1 to 32, normal or reflected, fed by the bits
  shifted out or in; `src/mt_crc.v`);
- **edge capture (sniffer)**, `CFG[30]`: every cycle whose input level differs from the
  previous cycle pushes `{level, NOW[30:0]}` into the RX FIFO (section 4.6) [3b578e5].

The register map is in `docs/info.md` and Plan 2's pinned decisions
(`docs/superpowers/plans/2026-12-10-plan2-timed-ports.md`). The exact rules:

```
time rule:   a command for time T acts on the first cycle c with (int32)(c - T) >= 0;
             if T has already passed when the store commits: next cycle, LATE = 1

transfer starting at t0, bit period P:
   cycle:   t0        t0+P/2     t0+P      t0+3P/2    t0+2P  ...
   out:     |<-- bit 0 -------->|<-- bit 1 -------->|<-- bit 2 ...
   in:               ^sample 0            ^sample 1
   clk:     leading   trailing  leading   trailing    (CPOL/CPHA pick the data edge)
pads: every pin changes one clock after its internal time (registered pads)
```

### 2.3 Pin mux, CRC, load/debug port

**Pin mux** (`src/mt_pinmux.v`): 20 protocol pins, `uo_out[6:0]` (out), `uio[7:0]`
(bidirectional), `ui_in[7:3]` (in). Any port can read any pin and drive any output-capable
pin; unclaimed pins follow `GPIO_OUT`/`GPIO_OE`; two ports on one pin: the lower port number
wins; an open-drain pin never drives 1 (both proven formally, section 5.4). Registering the
mux output before the pads cut the slow-corner critical path from -4.56 ns to -1.97 ns before
layout [db5bea5].

**CRC**: one bit per clock. In reflected mode the C function `mt_crc_config` bit-reverses the
polynomial, so the hardware needs no reversal network (11150 -> 8413 um^2 [847fe7f]). The
Python model checks the published check values of CRC-5/USB, CRC-8/SMBUS, CRC-15/CAN,
CRC-16/USB, CRC-16/XMODEM and CRC-32 [977e30a].

**SPI load/debug port** (`src/mt_spi_dbg.v`): an SPI target (mode 0) on `ui_in[2:0]` /
`uo_out[7]`, synchronized into the core clock (one clock domain, SCK at most clk/4). WRITE
and READ frames with a 24-bit address reach IMEM, DMEM and debug registers: run/halt per
thread, single step, PC and register access of a stopped thread, per-thread status, ID word
`0x4D540001`. `tools/mtload` turns an ELF into these frames for simulation, the FPGA
bridge or the demo board (section 7).

## 3. Programming model

A program is ordinary C. `sw/include/metronome.h` is static inline functions over volatile
registers; no compiler changes. Each thread gets a 512-byte stack from `crt0.S` and a function.

**Exact timing without counting instructions** (`sw/examples/blink.c`):

```c
uint32_t t = mt_now() + 100, level = 0;
for (;;) {
    mt_wait_until(t);        /* this thread stops until cycle t, the others keep running */
    level ^= 1u;
    mt_gpio_write(level);
    t += 600;                /* 50 kHz square wave at 60 MHz, whatever -O level */
}
```

**A UART transmitter is one port configuration and one store per byte:**

```c
mt_port_setup(0, MT_CFG_PINS(MT_PIN_UO(0), MT_PIN_NONE, MT_PIN_NONE) |
                 MT_CFG_LSB_FIRST | MT_CFG_IDLE_HIGH, uart_period(115200), 10);
mt_port_put(0, 0x200u | ('A' << 1));       /* start bit 0, 8 data bits, stop bit 1 */
```

**A receiver timestamps the edge in hardware** (`sw/lib/uart.c`): `WAIT` records the exact
cycle E of the start bit's falling edge; C writes `START_AT(E + P)` and the port samples
every data bit at its middle. C only has to be faster than one bit time.

**Multi-pin protocols are several ports started on the same cycle.** I2C (`sw/lib/i2c.c`):
one open-drain port shifts the SCL waveform as data, a second shifts SDA a fixed number of
cycles later; START/STOP are `OUT_AT` level changes. JTAG (`sw/lib/jtag.c`): port A drives
TCK and TDI and samples TDO, port B shifts TMS; the TAP state is tracked in C and
`jtag_goto()` finds the shortest TMS path to any state [fd7fa81]. SPI CS# can be a second
port whose `OUT_AT` drops it exactly P cycles before the first SCK edge (`sw/lib/spi.c`).

## 4. Protocols demonstrated

All results are RTL simulations of the whole chip (`tt_um_metronome_protocol_emu` with the
IHP SRAM behavioural models), with the C program loaded through the SPI load port by
`tools/mtload`, as on silicon. Each wire is checked by **two independent oracles**: a cocotb
device model acting as the far end (`test/models/`), and **sigrok**'s protocol decoders run on
a per-cycle recording of the pads (`test/sigrok_decode.py`). Neither shares code with the
chip, the ISS or the C drivers. Gate-level runs: section 5.8. Hardware: TODO.

### 4.1 UART [08146ce, 2567cf3; `test/test_protocols.py`]

TX at P = 2, 3, 16, 23, 29, 30, 37, 41, 64 and 65535 clocks; 8N1, 7E1, 8E1, 8O2 and 5N1 with
random text. RX + echo with a background receive thread at P = 53, 56, 64; RX on a `ui_in`
pin; timeouts; framing, parity and baud errors detected.

### 4.2 SPI controller, modes 0 to 3 [20f6a8b, 2567cf3]

`sw/examples/spi_flash.c` against a 25-series NOR flash model: JEDEC ID, write enable, page
program, status polling, read back. All four modes, each with CS# by GPIO and by a second
port's `OUT_AT` (8 tests); with CS# by port the first SCK edge must come exactly the
programmed number of cycles after CS# falls.

### 4.3 I2C controller, 100 kHz and 400 kHz [954fd9e; `test/test_i2c.py`]

`sw/examples/i2c_eeprom.c` against a 24C02 model on an open-drain bus: NACK on a missing
address, page write, acknowledge polling, random read with repeated START, sequential read.
The bench checks that no pad drives 1 on the bus and measures the UM10204 table 10 timings
(tLOW, tHIGH, START/STOP setup and hold, data setup and hold) at both speeds.

### 4.4 JTAG host [fd7fa81; `test/test_jtag_swd.py`]

`sw/examples/jtag_idcode.c` (.text 2108 B) against a two-device IEEE 1149.1 TAP chain model
(IR lengths 4 and 5, `test/models/jtag_tap.py`): chain enumeration by IDCODE, total IR
length, a BYPASS chain test with a random pattern, IDCODE through a BYPASSed device, an IR
scan ending in Pause-IR. Tested at TCK period P = 8, 13 and 40 clocks. sigrok's `jtag`
decoder must agree with the model on every TAP state and every IR/DR bit string. P >= 8
because TDO passes the 2-flop input synchronizer.

### 4.5 SWD host [fd7fa81]

`sw/examples/swd_mem.c` (.text 2164 B) against an SWJ-DP + MEM-AP + memory model
(`test/models/swd_target.py`, which resolves SWDIO and flags contention): JTAG-to-SWD switch
sequence, DPIDR, power-up, AP IDR, a word written to target memory and read back, then a
deliberate FAULT, STICKYERR, ABORT and recovery. Tested at P = 8, 12, 33, plus injected WAIT
answers (retried and counted), a bad parity bit, and a target that never got the switch
sequence. sigrok's `swd` decoder must agree with the model on every request, ACK and data
word. All 10 JTAG/SWD tests pass [fd7fa81].

SWD needed a workaround for a real port limitation: the port cannot switch a pin between
output and input on an exact cycle. The driver stops SWCLK low (allowed by SWD) and rewrites
the port's CFG between push-pull and open-drain-all-ones (released, still sampling). Each
turnaround is still exactly one SWCLK period; it costs a pause and needs the SWDIO pull-up
ADIv5 asks for anyway (section 8).

### 4.6 The chip debugs its own bus: edge-capture sniffer [3b578e5; `test/test_sniff.py`]

Any port can record every change on any pin as `{level, NOW[30:0]}` words in its RX FIFO,
without claiming the pin. In `sw/examples/sniff.c`, thread 0 sends UART text on `uo_out[0]`
while thread 1 captures that same pin through port 1, copies the edges to DMEM, and decodes
the bytes back from the edge times alone, in C. The full-chip test requires the captured
edges to equal the pad waveform **exactly** (pad edge = word time + 1, from the registered
pads), decodes both the pad recording and a waveform rebuilt from the captured edges with
sigrok, and forces an overflow at P = 6 to show that a lost edge sets `RX_OVERFLOW` instead
of disappearing. The demo keeps up with any data for P >= 32. Cost: a 2:1 mux in front of
the RX FIFO write, no new registers; estimated utilization 66.3% vs 66.4% [3b578e5]. Checked
in every layer [3b578e5]: GPU ISS (1000 of 20k seeds cross-checked, 0 disagreements), RTL
lockstep 178/178 (a timestamp+1 mutant fails 3), formal, full chip 4/4.

### 4.7 Several protocols at once, with identical timing [e2d6cd4; `test/test_all_four.py`]

UART (port 0), SPI flash (port 1), I2C EEPROM (ports 2, 3) and a GPIO blink run on four
threads from a common start cycle (`sw/examples/all_four.c`). After checking each protocol's
results with models and sigrok, the test **runs each protocol alone** and requires every one
of its pin changes to happen **at the same picosecond** as with all four running: 143 UART,
874 SPI, 518 I2C and 41 blink pin changes, all identical. Negative control: delaying the
blink by 4 cycles only when thread 2 runs is caught. (A 2-cycle delay is invisible, because a
thread issues every 4th cycle.)

Building this demo found a real driver bug: the UART receiver armed its next start-bit
watcher after the stop-bit sample, about P/2 late at P = 64, and the error accumulated until
byte 5 was off by a bit. Fixed by arming during data bit 7 [e2d6cd4].

### 4.8 WS2812 and 1-Wire (preliminary, not merged)

On branch `worktree-agent-acd1ef5704ee9be3a` [21fc2eb, 3dc2192]: `sw/lib/ws2812.c` encodes
each LED bit as 3 port sub-bits of 25 cycles (T0H 0.417 us, T1H 0.833 us, bit 1.25 us at
60 MHz), checked by a model and sigrok's `rgb_led_ws281x`. `sw/lib/onewire.c` drives a
DS18B20 model (reset/presence timed by `WAIT`, ROM commands, scratchpad, Dallas CRC8),
checked against Maxim timing and sigrok's `onewire_link`/`onewire_network`. WS2812 full-chip
tests pass; the 1-Wire full-chip test needs one re-run after a test bug fix (`docs/STATUS.md`
[22827d2]). Both found port limitations (section 8).

### 4.9 Code size after link-time optimization

IMEM is 4 KB. Building with `-flto` (after adding `memset`/`memcpy`/`memmove`/`memcmp` in
`sw/lib/mem.c`) cut .text [28b3339]: all_four 3912 -> 3372 B, i2c_eeprom 2940 -> 2572,
uart_echo 2840 -> 2520, spi_flash 1724 -> 1560, uart_hello 976 -> 836. JTAG and SWD examples
are 2108 and 2164 B [fd7fa81]; preliminary: ws2812_chain 780 B, onewire_ds18b20 2496 B
[3dc2192]. LTO deleted write-only result buffers that the host reads by ELF symbol;
`-fno-ipa-reference-addressable` prevents it, and `sw/tests/libc.c` fails without it. No
driver timing changed [28b3339]. sniff.c size: TODO.

## 5. Verification methodology

A bug must get past several **independent** checks to reach silicon. The reference for every
behaviour is a cycle-accurate Python ISS written first (`model/metronome/iss.py`,
`ports.py`, `crc.py`); the RTL is built to match it.

```mermaid
flowchart LR
  spec[Plan rules<br/>exact cycles] --> iss[Python ISS]
  spec --> gpu[GPU ISS<br/>PyTorch, written separately]
  spec --> rtl[RTL]
  spec --> fml[Formal shadow models]
  act[riscv-arch-test<br/>QEMU signatures] --> iss
  act --> rtl
  iss <-->|0 disagreements| gpu
  iss <-->|lockstep: every instruction,<br/>every pad, every cycle| rtl
  fml -->|BMC + unbounded proof| rtl
  rtl --> pads[Pad waveforms]
  pads --> dev[cocotb device models]
  pads --> sig[sigrok decoders]
```

### 5.1 ISS lockstep, every pad every cycle

`test/lockstep.py` runs RTL and ISS on the same program and compares every retired
instruction (PC, instruction, destination register and value, memory address, mask, data,
trap) and **the value and output enable of every pad in every cycle** [7d79a63], continuing
until every port is idle [b3556a1]. Random programs from `model/metronome/rgen.py` (built
from "atoms" so every program terminates): core only 2000/2000 [9f3e9f3]; with timed ports
3000/3000 and 6000/6000 [b3556a1], plus 600/600 from the GPU-oriented generator. No RTL/ISS
mismatch was found in random runs; they did find a harness race (cocotb applies an input
write after the callback: 14 false mismatches), fixed in the harness [b3556a1]. Directed
lockstep found real bugs: a TX word pushed in the same cycle a transfer started was sent
twice [bfd1dc6]; the ISS did not model `GPIO_IN` reading back output pins [7d79a63].

### 5.2 An independent second model on the GPU

`model/metronome/gpu_iss.py` is a second ISS written separately in PyTorch, vectorised over
thousands of programs, including ports, pin mux, CRC and pads, so that the Python ISS is not
the only judge. Core: 100,000 programs, 2000 cross-checked, 0 disagreements; 7 seeds cover all
215 observed features and run in RTL lockstep on every regression [a5b95ff]. Ports: 100,000
programs x 6000 cycles in 320 s; 10,000 cross-checked with **0 disagreements** on all state
and a hash of every pad every cycle [fbaeb48]. It found one specification gap (PERIOD changed
during a timed WAIT), made a documented software rule [59c414d]; formal found it too.

### 5.3 Device models and sigrok as third-party oracles

The device models (UART, SPI NOR in modes 0-3, I2C EEPROM on a wired-AND bus, JTAG TAP chain,
SWD target) are tested against bit-banged Python controllers, including error cases [af74e07,
fd7fa81]. The sigrok path is tested on hand-built waveforms before being trusted [7c2ef47].
sigrok-cli 0.7.2 is used unmodified.

### 5.4 Formal verification

SymbiYosys (`formal/`, `make -C formal`, `make -C formal rvfi`):

- **riscv-formal 44/44** on `mt_core` [f1c74a1], thread 0 against the spec with threads 1-3,
  memory and debug inputs unconstrained. Its one bug was in our RVFI adapter [11f8c91].
- **Property proofs** (BMC + unbounded PDR/k-induction): thread isolation, SPI debug port,
  MMIO, CRC against a differently written reference [f3dbe28], SRAM register file equal to
  the flop one [11f8c91].
- **Timed port** (`formal/port.sby`) [d9b243d]: a shadow model from the ISS rules; OUT_AT
  exact, START_AT never early, FIFO no loss/duplicate/reorder (symbolic tracked word), bit
  timing without gaps, WAIT returns the true event cycle, timeouts; sniffer properties added
  in [3b578e5].
- **Pin mux** (`formal/pinmux.sby`): at most one driver per pad, lower port wins, open-drain
  never drives 1, unclaimed pads follow GPIO [d9b243d].

### 5.5 RISC-V architectural tests [2780b68; `verif/arch-test/README.md`]

`scripts/arch-test.sh` runs the official riscv-arch-test (ACT4) RV32E `E` suite on both the
ISS and the RTL core: **39/39 tests pass on both, 156/156 checks** (signature equal to the
reference word for word, and the self-checking build reaches its pass point). References come
from QEMU (`-cpu rv32e`) because Sail is not installed. The tests need 16-129 KB of code, so
`verif/arch-test/tb_arch.v` builds the unchanged `mt_core`/`mt_periph` with larger
behavioural memories; `src/` is untouched. Negative controls: one changed expected word fails
on both models; a mutated `sra` fails E-sra/E-srai on the RTL. Not run: M/Zb*/Zc* (not
implemented) and privileged tests (need standard M-mode CSRs).

### 5.6 Code coverage (preliminary, not merged)

Verilator coverage of the cocotb regression (`scripts/coverage.sh`), on branch
`worktree-agent-a822426bb26536412`, measured on main as of 9d368fa
[`mutation/RESULTS.txt` at 21873e4]: **line 99.6% (270/271), toggle 88.2%, expression 94.6%**.
Every module has 100% line coverage except `mt_spi_dbg` (98.3%: an unknown SPI command byte
is never sent). Expression gaps: `mt_decode` 76.1% (illegal-encoding conditions never
exercised, the same gap as its mutation survivors). Toggle gaps are mostly unreachable or
large values: reserved CFG bits, PERIOD >= 1024, times above ~2^18 cycles. The sniffer and
JTAG/SWD suites were added to the coverage script afterwards; re-run: TODO.

Functional coverage from the GPU runs: 215 core and 143 port features, all hit [a5b95ff,
3b578e5].

### 5.7 Do the checks catch bugs? Mutation testing (preliminary, not merged)

Injected-bug checks merged on main: port formal killed 11/11 injected bugs (`docs/STATUS.md`
session 5-6; the summary file is git-ignored: TODO record in a commit) and pin-mux formal 4/4
[af4e108]; early hand mutation: ISS tests 4/4 [93c8d99], RTL lockstep 6/6 [9f3e9f3].

The mcy campaign [`mutation/RESULTS.txt` at 21873e4] mutates each module 199 times. A mutant
is killed by (1) RTL-vs-ISS lockstep (directed, selected random and seeded programs) or, for
its survivors, (2) the full-chip suites. Survivors of both go to a Yosys equivalence proof.

| Module | Killed | Proved equivalent | Not proved | Kill rate | Excl. equivalent |
|---|---|---|---|---|---|
| mt_alu | 186 | 9 | 4 | 93.5% | 97.9% |
| mt_core | 168 (22 only by full chip) | 12 | 19 | 84.4% | 89.8% |
| mt_decode | 175 | 5 | 19 | 87.9% | 90.2% |
| mt_pinmux | 177 | 9 | 13 | 88.9% | 93.2% |
| mt_port (before sniffer) | 170 | 8 | 11 (+10 unfinished) | 89.9% | 93.9% |

Survivors, judged by hand:

- **mt_alu**: all 4 are equivalent in simulation (two arms of a parallel case selected at
  once; the simulator's priority hides it). Not a test gap.
- **mt_decode**: 15 survivors turn an illegal instruction legal (RV32E registers >= x16,
  bad funct3/funct7, an unknown opcode). **Test gap**: a directed illegal-encodings test.
  The other 4 only affect instructions that are illegal anyway.
- **mt_pinmux**: all 13 need pin conflicts no test builds (three ports on one pin, a data pin
  equal to another port's clock pin). **Test gap**, low risk (misconfigurations): a
  pin-conflict matrix test.
- **mt_core**: mostly the debug port on threads 1-3 (single step, PC write, halt, register
  writes), which `test_system` exercises mainly on thread 0; restart after EBREAK on one
  thread index. **Test gap**: loop the debug tests over all threads.
- **mt_port**: large values no test uses (PERIOD or timeouts >= 1024, WIDTH clamp), shifter
  corners at particular widths, unmapped register reads; four judged unreachable.

`mt_port` on the current (sniffer) RTL: TODO.

### 5.8 Gate-level simulation (preliminary, not merged)

On branch `worktree-agent-accbaa78ad17f9f2b` [4ecd9d7, 9fff8d8; `test/README.md` there],
`scripts/gl-test.sh` runs the full-chip suites on a synthesized netlist with the IHP cell and
SRAM models. Status (`docs/STATUS.md` [22827d2]): **system 12/12 and the UART suites pass on
gates**; other suites TODO. The register file has no reset by design; RTL tests zero it from
cocotb, so on gates the chip zeroes it itself (each thread runs `x1..x15 = 0; ebreak`, then
reset). Gates run about 15x slower than RTL. RTL-vs-netlist equivalence (eqy) is nearly
working (TODO). The netlist is from local synthesis; the post-layout netlist needs a passing
chip build.

### 5.9 Not done yet

eqy, gate-level runs of all suites, ngspice checks of I2C rise times, hardware tests: TODO.

## 6. Physical design

Die 1724.16 x 710.64 um (8x4 tiles); pins on the top edge. IMEM and DMEM are two IHP
`RM_IHPSG13_1P_1024x32` macros, about 23% of the die; their power hookup follows Tiny
Tapeout's `ttihp-cmos5l-sram-example` [07ae1dd].

### 6.1 Area: 90.9% -> 66%

| Step | Result | Source |
|---|---|---|
| Register file in two 2P_64x32 SRAM macros | CI build failed the power-grid check (PSM-0069) | [31faf81] |
| Register file back to flops, only the proven 1P macros | 44.9% of die | [31faf81] |
| Four timed ports, registered pads | 67.1% by synthesis | [db5bea5] |
| CI chip build #3 | **failed placement at 90.9% utilization** | [177caca] |
| Area fix chosen from a measured sweep | **66.4% estimated** | [bc69a42] |

Synthesis underestimated the real flow. From build #3's logs [177caca]: strategy "DELAY 4"
added 11,487 buffers (~94k um^2); reset-less flops got a tie cell each (5,220, ~38k); hold
repair added 5,773 delay cells (~94k), mostly for paths -0.035 ns short, caused by a 0.25 ns
clock uncertainty that also applies to hold plus a 0.1 ns hold margin.

To avoid a 40-minute CI run per try, `scripts/place-estimate.sh` reproduces the flow locally
(LibreLane's own synthesis, then floorplan, placement, repair, clock tree and timing repair),
calibrated on build #3 [11b8703]. A sweep of 37 configurations [5254db5]:

| Configuration | Utilization | Setup slack typ / slow (ns) |
|---|---|---|
| CI settings (DELAY 4) | 89.0% | +7.84 / +2.76 |
| AREA 2 synthesis | 77.3% | +5.75 / -0.38 |
| AREA 2 + uncertainty 0.15 + hold margin 0.05 (**chosen**) | 66.4% | +5.94 / -0.13 |
| DELAY 4 + register file in SRAM | 63.4% | +6.96 / +1.10 |

The owner chose the third row [bc69a42]: 60 MHz at the typical corner, about 59.5 MHz at the
slow corner.

### 6.2 Then routing congestion (CI build #4)

Build #4 (bc69a42) **placed successfully**, so the area fix worked, but GitHub cancelled it at
the 6-hour limit inside detailed routing (earlier builds took ~40 minutes). From its log
(`ci-logs/gds4_3_gds.txt`, git-ignored; summary in `docs/STATUS.md` [5b9d5d4] and
`scripts/pe/route-sweep-results.md` [b5577c4, preliminary]):

- global routing: **Metal3 90.2%** (overflow 6835), Metal2 83.1% (1187), Metal4 37.0% (188),
  total overflow 8210, wire length 3.78 m;
- detailed routing: 58,509 -> 36,899 violations in the first iterations, then stuck between
  about 6,500 and 8,000 per iteration until the timeout.

Reading: Metal3 is the **only horizontal signal layer** (Metal1 is not routed, TopMetal1 is
Tiny Tapeout's power layer, and the flow caps signal routing at Metal4), while vertical
demand has two layers. At 66% utilization placement already spreads cells evenly, so lower
target density or cell padding cannot help (padding raises effective utilization). The fix
has to remove wires and cells. Our area estimate measured cell area only; it said nothing
about wires, which is how this got past it.

### 6.3 The fix in progress (preliminary)

On branch `worktree-agent-ae5b5a009941f0da6` [b5577c4]: `scripts/route-estimate.sh` extends
the local flow through global routing with CI's settings; `scripts/pe/hotspots.py` maps
routing demand back to RTL modules. Calibration of the
local global router against build #4 is not finished (TODO). Standard-cell area after
synthesis (AREA 2) for the candidate changes:

| Variant | Synth um^2 | vs build #4 |
|---|---|---|
| build #4 configuration | 541,318 | - |
| FIFO depth 2 | 500,343 | -41k |
| three ports | 477,734 | -64k |
| **latch register file** | 454,281 | -87k |
| latch register file + FIFO 2 | 410,526 | -131k |
| latch + FIFO 2 + three ports | 355,259 | -186k |
| register file in 2 x 2P SRAM | 340,514 | -201k (+2 macros) |

The **latch-based register file** (owner's idea, Ibex style) stores the 60 register words
(15 per thread, RV32E x1-x15) in standard-cell `dlhq_1` latches with one `lgcp_1` integrated
clock gate per word and registered write data. It saves about as much cell area as the SRAM
version without its risks: no macro (so no repeat of the PSM-0069 power-check failure), no
703 um-wide block in the routing, and no 5.1 ns SRAM read in the critical path [b5577c4]. It
sits behind a define, off by default; simulation and formal keep the flop model, and the
equivalence bench `test/run_regfile_latch.sh` has not run to completion (TODO). Routing
results for every variant: TODO. The next CI build needs the owner's permission to push.

**Considered and rejected: TSPC or hybrid-latch flip-flops (HLFF).** Smaller or faster
custom flop styles do not exist in the IHP standard-cell library, so they would mean drawing,
characterizing and signing off custom cells inside a Tiny Tapeout flow, and dynamic TSPC
latches are fragile at low clock rates. More importantly, the problem is wires, not flop
type: a different flop has the same nets, so it would not lower Metal3 demand
(`docs/STATUS.md` [5b9d5d4]). What helps is fewer cells: a latch plus one shared clock gate
per word replaces a flop and its per-bit write-enable logic (-87k um^2 above).

Confirmation by a CI chip build, precheck, final timing at all corners and IR drop: **TODO**.

### 6.4 SRAM power findings

The 2P_64x32 macros, which Tiny Tapeout's example does not use, failed the power-grid
connectivity check in CI [31faf81]; we kept only the 1P macros whose power hookup the example
has proven. The SRAM data inputs had the worst hold slack (-0.705 ns) [177caca].

## 7. FPGA flow and demo-board loader

`fpga/` wraps the unchanged chip RTL for the Real Digital Boolean Board (Spartan-7 XC7S50):
block RAM behaving like the IHP macro wrapper, an MMCM making 60 MHz (50 MHz option), and a
UART-to-SPI bridge so `tools/mtload` loads programs over USB [7141c5e, 33d3207]. All tested
in simulation; Yosys estimates ~6.4k LUTs (20%) and 2 RAMB36 [33d3207]. Open: every pin in
`fpga/boolean.xdc` is marked VERIFY (written without the board files), and `build.tcl`
refuses to run until the owner checks them. Vivado build and hardware tests: TODO.

**Demo-board loader** [9d368fa]: `tools/mtload/rp2350/mtload_fw.py` runs under MicroPython on
the Tiny Tapeout demo board's RP2350. It selects the project, sets the clock (60 MHz or
slower), and bridges USB serial frames to bit-banged SPI mode 0 with the same framing as the
FPGA bridge, plus commands for a `uo_out` capture and chip reset. On the PC side
`--backend demoboard` uploads the firmware through the raw REPL. 14 tests run the firmware
under CPython against a fake board and a Python model of the debug port, covering the whole
loader path (ELF load, run, status, registers, step); a mutant that samples MISO after SCK
rises fails 4. On a real board: TODO (`tools/mtload/README.md` VERIFY list).

## 8. Limitations and future work

**Port limitations found by writing drivers.** Each new protocol was a test of "no
protocol-specific hardware". These are the places where it showed:

1. **No timed direction switch for a bidirectional pin** (SWD turnaround). Worked around by
   a CFG write while SWCLK is stopped; costs a clock pause per turnaround [fd7fa81].
2. **The CRC unit sees every port sub-bit.** With multi-sub-bit encodings (WS2812 3 sub-bits
   per bit, 1-Wire 14 per slot) it cannot run on the bus port; 1-Wire computes CRC8 in C or
   on a spare pin-less port fed the bytes [3dc2192, preliminary].
3. **No TX underrun flag.** If the TX FIFO runs dry mid-stream there is no sticky flag; the
   WS2812 driver infers underrun from "busy" at the frame's end cycle and can miss gaps of a
   few cycles [3dc2192, preliminary].
4. **Every sample is pushed.** A 1-Wire slot puts all 14 sampled sub-bits into the 4-deep RX
   FIFO, so the CPU must pop each word even when one sample matters [3dc2192, preliminary].
5. **Clock stops between words** when the word width changes, and WIDTH is at most 32, so long
   JTAG scans are split (pauses are legal in JTAG) [fd7fa81].
6. Earlier drivers: no "start on event" (UART RX needs C code inside the first bit time, so
   RX needs P >= 40, `sw/include/uart.h`); I2C clock stretching is detected but not followed;
   no set/clear aliases for `GPIO_OUT`/`GPIO_OE` (all_four gives each register one writer
   thread); PERIOD must not change while a timed WAIT is armed.

Plan 3 Task 1 (`docs/superpowers/plans/2026-12-11-plan3-stretch-and-finish.md`) adds start
on event, a "WAIT armed" status bit and GPIO set/clear aliases on an unmerged branch; merging
depends on the routing fix, since every gate added now costs Metal3 tracks. Items 1-4 above
are not planned in hardware yet.

**Other limits.** IMEM is 4 KB: all_four uses 3372 B after LTO [28b3339]. Stretch goals not
done: target roles with an external clock, line coders (NRZI, bit stuffing, Manchester),
clock recovery, USB low speed, 10BASE-T, PS/2, CAN. Nothing is verified on hardware yet.

## 9. How AI assistance was used

The competition asks entrants to describe AI use. This project was built with **Claude Code**
(Anthropic's coding agent) as the main engineering assistant. TODO(owner): confirm or adjust.

**What Claude Code did.** It drafted the design document and plans and wrote most of the
RTL, models, C runtime and drivers, benches, formal harnesses, scripts and documentation,
including this draft. It ran the tools and wrote measured numbers into commit messages and
`docs/STATUS.md`.

**How the work was organised.** A main session planned and reviewed; independent tasks went
to parallel agents, each in its own git worktree and branch (drivers, formal, mutation, GPU
model, area sweep, FPGA, JTAG/SWD, sniffer, arch tests, gate level, routing); the main session
reviewed and merged each (tests pass, no attribution lines). All state lives in the
repository (`CLAUDE.md`, `docs/STATUS.md`, plans).

**What the human owner decided** (`docs/STATUS.md`, design doc section 11, commit messages):
the approach (C only, approach A of four); approval of the design doc and each plan; local
tool installs and machine budget; the area fix from the measured sweep [bc69a42]; the
latch-based register file as a routing fix to try [5b9d5d4]; that every GitHub action needs
explicit permission; that commits carry only the owner's authorship (this section is the
disclosure instead); and the physical checks only the owner can do (FPGA pins, Vivado,
demo board).

**Where the AI got things wrong, and what caught it:**
- A mutation helper planted a bug and failed to restore it because it checked `git diff`,
  which ignores untracked files; the system tests caught it on the next run [1a70fd4].
- The FPGA pin file was written from memory; it is marked VERIFY and the build refuses to run
  until a human checks it [33d3207].
- The 14 false lockstep mismatches (section 5.1) came from the test harness, diagnosed against
  both models before any RTL change.
- The area estimate was trusted as a proxy for "will route"; build #4 showed it is not
  (section 6.2). The routing estimator now measures wires directly.

The rule we followed: trust nothing on one check, and put only numbers written down by a tool
run, with their commit, in this document.

## 10. How to reproduce

```bash
scripts/setup-tools.sh            # all tools into tools/ (no system installs, no sudo)
source scripts/env.sh
scripts/run-tests.sh              # every suite in parallel (ISS, lockstep, random shards,
                                  # protocols, i2c, all_four, jtag, swd, sniff, arch_test, FPGA sim)
python -m pytest model/tests      # ISS, C runtime, GPU model cross-check
make -C formal; make -C formal rvfi
formal/port_mutants.sh            # 11 injected port bugs, each must fail
scripts/arch-test.sh              # riscv-arch-test RV32E (setup: verif/arch-test/README.md)
python model/gpu_port_fuzz.py --seeds 100000 --batch 50000 --check 10000   # CUDA GPU
scripts/place-estimate.sh out/pe  # local area/timing estimate of the chip build
make -C sw build/all_four.elf
```

Single demos: `make -C test TB=tb TESTS=test_protocols` (also `test_i2c`, `test_all_four`,
`test_jtag_swd`, `test_sniff`). FPGA: `fpga/README.md`. Loader: `tools/mtload/README.md`.

## Appendix: TODO list for the final version

- Routing fix: calibrate the local global router against build #4; measure routing for the
  latch register file and the other variants; run the latch-vs-flop equivalence bench; then a
  CI chip build (owner permission to push): utilization, timing at all corners, IR drop,
  precheck.
- Merge the coverage/mutation branch; re-run coverage with sniff/JTAG/SWD; mcy for `mt_port`
  on the sniffer RTL; add the tests the survivors asked for (illegal encodings, debug port on
  all threads, pin-conflict matrix, unknown SPI command).
- Record `formal/port_mutants.sh` output on main in a commit.
- Merge WS2812/1-Wire after the 1-Wire full-chip re-run.
- Gate-level: merge the flow, run all suites, finish eqy; post-layout netlist after a passing
  build.
- Plan 3 Task 1 port upgrades: merge only if routing allows.
- ngspice checks of I2C rise times.
- FPGA: verify pins, Vivado build and timing, hardware demo with a logic analyzer.
- Demo board: VERIFY list on real hardware.
- .text size of sniff.c.
- Team names; owner review of section 9.
