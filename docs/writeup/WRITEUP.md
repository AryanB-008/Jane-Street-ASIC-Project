# Metronome: a protocol emulator you program in C

Write-up for the Jane Street protocol emulator ASIC competition. Draft of 2026-12-16.

Target: IHP SG13CMOS5L through Tiny Tapeout, 8x4 tiles. Repository layout and commands:
`CLAUDE.md`. Datasheet: `docs/info.md`. Design doc: `docs/superpowers/specs/`.

Conventions: every number cites a file or a commit hash in brackets (`git show <hash>` prints
the measurement). Unmerged results are marked **preliminary**; anything not yet measured is
**TODO**.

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

Two decisions follow: **only C** (the one assembly file is the start-up code
`sw/lib/crt0.S`), and **no protocol-specific hardware**: the ports shift, time and compute CRCs
but do not know what a UART is. Ten protocols (section 4) are each a C file in `sw/lib/` on the
same ports; each new driver tested this rule, and its limits are listed in section 8.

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
so the pipeline needs **no forwarding, no hazard logic and no branch prediction**, and
single-port IMEM and DMEM see at most one access per cycle.

Threads replace interrupts. An MMIO access that cannot complete yet (FIFO full or empty,
`WAIT_UNTIL` not reached) does not commit; the thread replays it in its next slot. An idle
slot is never given to another thread, so protocols run side by side without disturbing each
other's timing (measured in section 4.4).

### 2.2 Timed ports

Four identical ports (`src/mt_port.v`, `mt_ports.v`), each with:

- a shifter of 1 to 32 bits per word, LSB or MSB first, bit period P = 2 to 65535 clocks;
- 4-word TX and RX FIFOs; queued words leave back to back with no gap;
- an optional clock output with CPOL/CPHA (SPI modes 0 to 3);
- `START_AT T` (next transfer's first bit at cycle T) and `OUT_AT T` (out pin rests at a given
  level from cycle T);
- `WAIT`: a pin watcher (low, high, rising, falling, optional timeout); `EVENT_TIME` returns
  the exact cycle E the condition held. With **start on event** (`WAIT[2]`) the port arms
  `START_AT = E + P` itself in cycle E, so a receiver has no software in its sampling path;
  `STATUS[10]` shows a WAIT that is armed and has not fired [c332cff, merged 9c81544];
- open-drain output, and a CRC unit (width 1 to 32, normal or reflected; `src/mt_crc.v`);
- **edge capture (sniffer)**, `CFG[30]`: every cycle whose input level differs from the
  previous cycle pushes `{level, NOW[30:0]}` into the RX FIFO [3b578e5].

GPIO gained write-1-to-set/clear aliases for `GPIO_OUT` and `GPIO_OE` (0x2000_0110 to
0x2000_011C), so several threads can share GPIO without read-modify-write races [9c81544].
The register map is in `docs/info.md`. The exact rules:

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

**Pin mux** (`src/mt_pinmux.v`): 20 protocol pins. Any port can read any pin and drive any
output-capable pin; unclaimed pins follow `GPIO_OUT`/`GPIO_OE`; two ports on one pin: the
lower port number wins; an open-drain pin never drives 1 (both proven formally, section 5.4).
Registering the mux output cut the slow-corner critical path from -4.56 ns to -1.97 ns before
layout [db5bea5].

**CRC**: one bit per clock. In reflected mode the C function `mt_crc_config` bit-reverses the
polynomial, so the hardware needs no reversal network (11150 -> 8413 um^2 [847fe7f]). The
Python model checks the published check values of six standard CRCs [977e30a].

**SPI load/debug port** (`src/mt_spi_dbg.v`): an SPI target (mode 0) whose frames reach
IMEM, DMEM and debug registers (run/halt and single step per thread, PC and registers of a
stopped thread, status). `tools/mtload` turns an ELF into these frames (section 7).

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

**A receiver lets the port find the edge.** `sw/lib/uart.c` arms a WAIT with start on event
and queues a dummy word; the port starts sampling P cycles after the start bit's falling
edge, so every data bit is sampled at its middle with no C code in between. A back-to-back
echo in one thread used to need P of about 200 clocks; now it works at **P = 22** (8N1), on the
ISS and on the full chip [a014200].

**Multi-pin protocols are several ports started on the same cycle.** I2C: one open-drain port
shifts the SCL waveform as data, a second shifts SDA a fixed number of cycles later;
START/STOP are `OUT_AT` level changes. JTAG: port A drives TCK and TDI and samples TDO, port
B shifts TMS; `jtag_goto()` finds the shortest TMS path to any TAP state [fd7fa81]. SPI CS#
can be a second port whose `OUT_AT` drops it exactly P cycles before the first SCK edge.

## 4. Protocols demonstrated

All results are RTL simulations of the whole chip with the IHP SRAM models, the C program
loaded through the SPI load port by `tools/mtload` as on silicon. Each wire is checked by **at
least two independent oracles**: a cocotb device model as the far end (`test/models/`), and
unmodified **sigrok** decoders run on a per-cycle recording of the pads with a 60 MHz time base
(`test/sigrok_decode.py`). Neither shares code with the chip, the ISS or the drivers.
Gate-level: section 5.7. Hardware: TODO.

### 4.1 Summary

.text of each example after `-flto`, measured with `riscv-none-elf-size` on `main` at 9eb4f7b
(IMEM is 4096 B; data and constants live in DMEM, `sw/lib/link.ld`):

| Protocol | Driver | Example (.text) | Checked by | Source |
|---|---|---|---|---|
| UART TX/RX | `uart.c` | uart_hello 940 B, uart_echo 2580 B | model, sigrok `uart` | 08146ce, 2567cf3, a014200 |
| SPI controller, modes 0-3 | `spi.c` | spi_flash 1560 B | NOR flash model, sigrok `spi` | 20f6a8b |
| I2C controller, 93.75/366 kHz | `i2c.c` | i2c_eeprom 2581 B | 24C02 model, UM10204 timings with RC rise, sigrok `i2c` | 954fd9e, 5df4287 |
| JTAG host | `jtag.c` | jtag_idcode 2108 B | 2-device TAP chain model, sigrok `jtag` | fd7fa81 |
| SWD host | `swd.c` | swd_mem 2164 B | SWJ-DP + MEM-AP model, sigrok `swd` | fd7fa81 |
| WS2812 LED chain | `ws2812.c` | ws2812_chain 780 B | chain model, every edge to the cycle, sigrok `rgb_led_ws281x` | b077d25 |
| 1-Wire + DS18B20 | `onewire.c` | onewire_ds18b20 2496 B | DS18B20 model (Maxim timing), sigrok `onewire_link`/`onewire_network` | 57f8587 |
| PS/2 keyboard host | `ps2.c` | ps2_keyboard 1704 B | keyboard model, sigrok `ps2` | edd09d4 |
| NEC infrared TX + RX | `nec_ir.c` | nec_remote 2176 B | receiver-module and remote models, sigrok `ir_nec` | edd09d4, 780dbae |
| DMX512 TX | `dmx.c` | dmx_frames 996 B | E1.11 receiver model, sigrok `dmx512` | edd09d4 |

Also: the sniffer demo `sniff.c` 1324 B, and `all_four.c` (UART + SPI + I2C + blink) 3428 B,
the largest program. LTO saved 8 to 14% per program [28b3339]; `-fno-ipa-reference-addressable`
keeps it from deleting result buffers the host reads by ELF symbol.

### 4.2 The first five: UART, SPI, I2C, JTAG, SWD

**UART** [08146ce, 2567cf3; `test/test_protocols.py`]: TX at P = 2 to 65535 clocks; 8N1, 7E1,
8E1, 8O2 and 5N1; RX + echo in a background thread and in the caller's thread; framing,
parity and +-4% baud errors detected. **SPI** [20f6a8b]: `spi_flash.c` against a 25-series NOR
flash model (JEDEC ID, page program, status polling, read back) in all four modes, with CS# by
GPIO or by a second port's `OUT_AT`, then exactly the programmed number of cycles before SCK.

**I2C** [954fd9e, 5df4287; `test/test_i2c.py`]: `i2c_eeprom.c` against a 24C02 model on an
open-drain bus: NACK on a missing address, page write, acknowledge polling, random read with
repeated START, sequential read. The bench checks that no pad drives 1 and measures the
UM10204 table 10 timings.

*Why 366 and 93.75 kHz, not 400 and 100.* On an open-drain bus a rising edge is the pull-up R
charging the bus capacitance C; it reaches 70% of VDD, a logic 1, only after 1.2 RC. Against
that rise the first presets failed the spec on a typical bus (2.2k x 100 pF): at 400 kHz SDA
became valid 1.19 us after SCL fell (maximum 0.9 us) [`sw/lib/i2c.c` header]. The header now
states eight timing rules that must hold for every RC up to the spec's budget (300 ns at
400 kHz, 1 us at 100 kHz). They fit only with SCL 50% low and a period of at least 156 cycles,
hence P = 164 cycles = **366 kHz** and P = 640 = **93.75 kHz**; running below the mode's
maximum is allowed. The test checks the rules by arithmetic and runs the EEPROM on a bus model
whose rising edges arrive 1.2 RC late [5df4287]. Recommended pull-ups: 4.7 kOhm (5.8).

**JTAG** [fd7fa81; `test/test_jtag_swd.py`]: chain enumeration by IDCODE, IR length, BYPASS,
an IR scan ending in Pause-IR, at TCK = clk/8 to clk/40; sigrok must agree with the model on
every TAP state and bit string. **SWD** [fd7fa81]: switch sequence, DPIDR, power-up, a target
memory word written and read back, then FAULT, STICKYERR, ABORT and recovery; injected WAIT
answers, a bad parity bit, a target that missed the switch sequence. 10/10 tests pass.

### 4.3 Five more: WS2812, 1-Wire, PS/2, NEC IR, DMX512

**WS2812** [b077d25; `test/test_ws2812.py`]: each LED bit is 3 port sub-bits of 25 cycles
(1 -> 110, 0 -> 100): T0H 0.417 us, T1H 0.833 us, bit 1.25 us at 60 MHz, frames back to back,
80 us reset; every edge checked to the cycle. **1-Wire** [57f8587; `test/test_onewire.py`]: a
slot is 14 sub-bits of 5 us on an open-drain pin; reset is two `OUT_AT`s, the presence pulse is
timed by the WAIT watcher; ROM commands, CONVERT T, scratchpad, Dallas CRC8 in software and on a
spare port's CRC unit; also an empty bus.

**PS/2 keyboard host** [edd09d4; `test/test_ps2.py`]: the keyboard model clocks at 10, 12.5 and
16.7 kHz. Checked: scan codes, answers to 0xED, 0xF2, 0xEE, 0xFF, a parity error and the 0xFE
resend; the host-side timing (CLK low >= 100 us before request-to-send, DATA changes only while
CLK is low, no pad drives 1); sigrok's `ps2` decoder for the device-to-host frames.

**NEC infrared** [edd09d4, 780dbae; `test/test_nec_ir.py`]: thread 0 sends frames and repeat
codes on a 38 kHz carrier (duty 1/3); thread 1 decodes the IR receiver model's output from
sniffer time stamps, so the chip hears itself. Checked: carrier frequency and duty on every
pulse, every burst start on the 562.5 us grid to the cycle, 108 ms repeat spacing, sigrok's
`ir_nec` on both lines, and a remote model with +-8% jitter and a broken frame. One test runs
in real time (7.35 M cycles).

**DMX512 TX** [edd09d4; `test/test_dmx512.py`]: one full packet (512 slots) and two short ones
the driver must pad to the 1204 us minimum; the receiver model checks E1.11 limits and exact
values (BREAK 120.000 us, MAB 12.000 us, no gap between slots), sigrok decodes every slot.

### 4.4 The chip debugs its own bus, and runs protocols side by side

**Sniffer** [3b578e5; `test/test_sniff.py`]: in `sniff.c`, thread 0 sends UART text while
thread 1 captures the same pin through port 1 and decodes it from edge times alone, in C. The
captured edges must equal the pad waveform exactly; a forced overflow must set `RX_OVERFLOW`.
Cost: a 2:1 mux in front of the RX FIFO, no new registers [3b578e5]. NEC RX reuses it.

**Four at once** [e2d6cd4; `test/test_all_four.py`]: UART, SPI flash, I2C EEPROM and a GPIO
blink run on four threads from a common start cycle. After the model and sigrok checks, each
protocol runs alone and every pin change must happen **at the same picosecond** as with all four
running: 143 UART, 874 SPI, 518 I2C and 41 blink pin changes, all identical; a blink delayed by
4 cycles only when thread 2 runs is caught. Building this demo found a real driver bug: the UART
receiver re-armed its start-bit watcher about P/2 late [e2d6cd4].

## 5. Verification methodology

A bug must get past several **independent** checks to reach silicon. The reference for every
behaviour is a cycle-accurate Python ISS written first (`model/metronome/`); the RTL is built
to match it.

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
  rtl --> sims[Icarus and Verilator]
  rtl --> gl[Netlist: EQY + gate-level sim]
  sims --> pads[Pad waveforms]
  pads --> dev[cocotb device models]
  pads --> sig[sigrok decoders]
```

### 5.1 ISS lockstep and the GPU model

`test/lockstep.py` runs RTL and ISS on the same program and compares every retired
instruction and **the value and output enable of every pad in every cycle** [7d79a63], until
every port is idle [b3556a1]. Random programs built from terminating "atoms"
(`model/metronome/rgen.py`): core 2000/2000 [9f3e9f3], with timed ports 6000/6000 [b3556a1].
Directed lockstep found real bugs: a TX word pushed in the cycle a transfer started was sent
twice [bfd1dc6]; the ISS did not model `GPIO_IN` reading back output pins [7d79a63].

`model/metronome/gpu_iss.py` is a second ISS, written separately in PyTorch and vectorised over
thousands of programs, so the Python ISS is not the only judge: 100,000 programs x 6000 cycles,
**0 disagreements** on all state and a hash of every pad every cycle [fbaeb48]; after the port
upgrades 159/159 port features hit, and the seeds that cover them run in RTL lockstep on every
regression [b90cfe0]. It found one specification gap (PERIOD changed during a timed WAIT), now
a documented software rule [59c414d].

### 5.2 Two simulators that must agree

Every cocotb bench also runs under Verilator (`SIM=verilator`, or `SIM=both`) [034ba7d, merged
14244cc]. All 32 suites pass on both with the same test counts; full-chip suites run 3 to 6
times faster on Verilator. Icarus stays the reference for X propagation, since Verilator is
2-state. The second simulator found two bench bugs and no RTL bug: a model that released a pin
to `z` lost it in a 2-state simulator, and a test changed SCK and MOSI in the same time step,
which the two simulators order differently [034ba7d].

### 5.3 Device models and sigrok as third-party oracles

Each device model is tested against a bit-banged Python controller, including error cases
[af74e07, fd7fa81]; the sigrok path is tested on hand-built waveforms first [7c2ef47].
Three sigrok decoder bugs (`ps2`, `dmx512`, `ir_nec`) are worked around and documented in
the benches.

### 5.4 Formal verification

SymbiYosys (`formal/`, `make -C formal`, `make -C formal rvfi`):

- **riscv-formal 44/44** on `mt_core` [f1c74a1], threads 1-3, memory and debug inputs
  unconstrained; its one bug was in our RVFI adapter [11f8c91].
- **Property proofs** (BMC + unbounded): thread isolation, SPI debug port, MMIO, CRC against
  a differently written reference [f3dbe28], SRAM register file equal to the flop one.
- **Timed port** [d9b243d]: a shadow model from the ISS rules; OUT_AT exact, START_AT never
  early, FIFO no loss/duplicate/reorder, gap-free bit timing, WAIT returns the true event
  cycle, sniffer [3b578e5], start on event; a late `OUT_AT` acts next cycle even at the 2^31
  wrap (an RTL fix, after removing the formal assumption that hid it) [c332cff].
- **Pin mux**: at most one driver per pad, lower port wins, open-drain never drives 1.
- Injected bugs: port formal caught 11/11, pin-mux formal 4/4 [af4e108].

**riscv-arch-test** [2780b68; `verif/arch-test/README.md`]: the official RV32E `E` suite
passes on the ISS and the RTL core, **39/39 tests, 156/156 checks**, against QEMU reference
signatures; a changed expected word and a mutated `sra` are both caught.

### 5.5 Coverage and mutation testing

Merged in 0804c98 and 06fb347 [`mutation/RESULTS.txt`]. Verilator coverage of the regression:
**line 99.6%, toggle 91.3%, expression 99.4%** (before the gap tests: 99.6%, 88.2%, 94.6%).
mcy made 199 mutants per module. A mutant is killed by RTL-vs-ISS lockstep or, if it survives,
by the full-chip suites; survivors of both go to a Yosys equivalence proof. The round-1
survivors showed where the tests were weak, and new test files were written for those gaps:
illegal encodings, thread restart, a pin-conflict matrix, the debug port on all four threads,
and for the ports `test_core_ports_gaps.py` (times near the 2^31 wrap, PERIOD up to 0xFFFF,
every WIDTH in both bit orders, CFG writes swept across a transfer's start cycle). They found
no RTL bug, and raised the kill rates:

| Module | Round 1 kill rate | Final kill rate | Excl. proved equivalent | Not proved |
|---|---|---|---|---|
| mt_alu | 93.5% | 95.0% | 99.5% | 1 |
| mt_decode | 87.9% | 95.5% | 97.9% | 4 |
| mt_pinmux | 88.9% | 93.5% | 97.9% | 4 |
| mt_core | 84.4% | 92.0% | 97.9% | 4 |
| mt_port | 83.4% | 92.5% | 98.9% | 2 |

Each remaining survivor is judged in `mutation/RESULTS.txt` (illegal-only encodings, rare
pin-claim combinations, an unmapped MMIO address, a WIDTH write during a transfer that the
software contract forbids, and similar). The port round also found a
specification gap, not a mutant: changing the bit order (`CFG[15]`) mid-transfer made RTL and
ISS disagree. The owner chose to make it undefined, like PERIOD and WIDTH changes [b78705f].

### 5.6 What the checks caught

A list of real bugs is more honest than kill rates. RTL or ISS: double-sent TX word
[bfd1dc6]; ISS `GPIO_IN` readback [7d79a63]; late `OUT_AT` at the wrap edge [c332cff].
Drivers: UART re-arm P/2 late [e2d6cd4]; after start on event, a re-arm 15 cycles late for
a sender a few percent fast, caught by the full-chip baud-error test and fixed by placing the
WAIT store directly after the RX load [a014200]; I2C presets that broke the spec with a
realistic pull-up rise, found by review because the benches had modelled instant rises
(section 4.2) [5df4287]. Bench bugs, diagnosed before any RTL change: 14 false lockstep
mismatches from a cocotb write race [b3556a1]; the two Verilator findings above; the
gate-level register-file reset (5.7); and two NEC bench bugs (section 9).

### 5.7 Netlist checks: equivalence and gate-level simulation

**EQY** (`scripts/eqy.sh`): RTL against a netlist, cells read as logic from the Liberty file,
SRAMs black boxes on both sides. **All 927 partitions are proved** on the synthesized netlist
[c7e053b] and on the **post-layout netlist** of the final chip, where resizer and clock-tree
buffers and hold cells are identities by their Liberty functions and physical-only cells vanish
[5a97e6b]. Plain name matching proved 877 of 928; the other 51 were closed cause by cause,
**without excluding any partition** (script header): 18 register copies made by synthesis are
found by `scripts/eqy_copies.py` and shown by a SAT proof to load exactly what their originals
load, then replaced by them; two names of one output net (`spi_miso`) are ordered the same on
both sides; and the SRAM enable partitions get the logic behind their pins (`[partition]
amend`).

**Gate-level simulation** (`scripts/gl-test.sh`): the full-chip cocotb suites on a netlist
with the PDK's cell and SRAM models, about 15 times slower than RTL. The register file has no
reset by design; RTL tests zero it from cocotb, so on gates the chip zeroes it itself (that
harness gap caused the only gate-level failures seen). **All 11 suites pass on the post-layout
netlist** [e5cdac9], and Tiny Tapeout's own gl_test passed in CI (section 6.1). Vivado's
netlist passes the ten suites run on it (section 7).

### 5.8 Transistor-level I2C pad check

Whether I2C works electrically depends on the pad and the pull-up, so `verif/analog/run.py`
simulates the PDK's own IO-cell netlists with its PSP103
transistor models in ngspice: 4, 16 and 30 mA pads x tt/ss/ff corners (25, 125, -40 C) x
pull-ups 1k-10k x bus capacitance 50-400 pF, 144 transients. Each is checked against the
UM10204 electrical limits and against our presets' timing, using the measured edges [228b909;
`verif/analog/README.md`, `results/summary.md`]. With the new presets every timing check holds
up to RC = 1.0 us at 100 kHz and 235 ns at 400 kHz, agreeing with the arithmetic in `i2c.c`.

The finding that matters is the low level. Tiny Tapeout's IHP top level instantiates the `uio`
pins with the **4 mA pad** [a24ef5d], and that pad does not meet I2C's VOL <= 0.4 V at a 3 mA
sink at any corner (0.94 V typical; at ss it cannot sink 3 mA). It works when the pull-up
current is small: worst-case VOL is 1.08 V with 1k (never a valid low), 0.47 V with 2.2k and
0.22 V with 4.7k. Hence the recommendation in `docs/info.md`: **4.7 kOhm pull-ups**, 100 kHz on
a bus up to about 200 pF, 400 kHz only on a short bus (about 50 pF). The 16 and 30 mA pads
would meet the spec with 2.2k. Limits: lumped capacitance, no Monte Carlo; the pad type comes
from the earlier IHP shuttle's top level.

## 6. Physical design

Die 1724.16 x 710.64 um (8x4 tiles); pins on the top edge. IMEM and DMEM are two IHP
`RM_IHPSG13_1P_1024x32` macros, about 23% of the die; their power hookup follows Tiny Tapeout's
`ttihp-cmos5l-sram-example` [07ae1dd]. This was the hardest part of the project. It is told in
order with the wrong turns, because the lessons are in them.

### 6.1 Result

The final configuration [667a688, 1cd0faa] changes only `src/config.json` and flow plug-ins, no
RTL. On main at 1cd0faa it passed **every official Tiny Tapeout CI check: gds, precheck,
gl_test and viewer** (GitHub run 49620049692; `docs/STATUS.md`, session 18 end [e755be6]).
The same layout was signed off locally with the OpenROAD version CI uses [e5cdac9;
utilization from the run's `final/metrics.json`, recorded in `docs/STATUS.md`]:

| Check | Result on the final layout |
|---|---|
| Full LibreLane flow | rc = 0; detailed routing 0 violations; antenna and LVS pass |
| Setup slack, 60 MHz | slow (1.08 V, 125 C) +0.18 ns; typ +6.45 ns; fast +9.78 ns |
| Hold | met at all corners |
| Utilization | 72.8% standard cells (79.1% with the SRAMs) |
| Gate-level simulation | all 11 full-chip suites pass on the post-layout netlist |
| Equivalence (EQY) | 927/927 partitions on the post-layout and on the synthesized netlist [5a97e6b] |
| Static IR drop | worst 2.77% of VDD over 30 cases; power grid fully connected (6.7) [940e3dd] |

In short: SRAMs at the right end of the die (x 868.84 and 1295.96 um, flipped), no Metal4
obstruction, global-routing layer derate 0.20, wire RC calibrated to the routed parasitics, a
1.0 ns slew limit, repair after global routing, a filler fix for LVS, the in-flow IR-drop report
off with its reason recorded, and the flip-flop register file (`src/config.json` comments).

### 6.2 Area: 90.9% -> 66%

CI build #3 **failed placement at 90.9% utilization** [177caca] although synthesis had said
67.1% [db5bea5]: strategy "DELAY 4" added 11,487 buffers (~94k um^2), and hold repair added
5,773 delay cells (~94k), mostly for paths 0.035 ns short, because the 0.25 ns clock uncertainty
also applies to hold. `scripts/place-estimate.sh`, calibrated on build #3 [11b8703], swept 37
configurations [5254db5]; the owner chose AREA 2 synthesis, clock uncertainty 0.15 ns and hold
margin 0.05 ns: **66.4%** estimated [bc69a42].

### 6.3 Routing: a wrong fix, then the floorplan

CI build #4 placed, but was cancelled at GitHub's 6-hour limit in detailed routing. Global
routing had **Metal3 at 90.2%**, the only horizontal signal layer by default (Metal1 unused,
TopMetal1 is Tiny Tapeout's power) [`scripts/pe/route-sweep-results.md`]. The violations that
never cleared were Metal4 shorts: binning them by position (`scripts/pe/drc_summary.py`) put
**12,417 of 15,013 inside the two SRAM footprints** [d9fb472]. The SRAMs block Metal1 and
Metal3, so a net that global routing sends across them has no horizontal layer and runs
wrong-way on Metal4 into the macros' power stripes.

*The wrong fix: Metal1 as a second horizontal layer, plus a Metal4 obstruction over the SRAMs.*
The local estimator showed overflow 0 and detailed routing of build #4's placement falling from
168,399 to 548 violations [d9fb472, 2876a18]. CI build #5 was worse than #4: CI's global router
gave Metal1 only 17,697 routing resources against Metal3's 199,636 and needed 102.5% of them;
detailed routing sat near 14,450 violations, about 13,900 of them Metal4 shorts, now on the
obstruction [`ci-logs/gds5_3_gds.txt`, kept locally; `docs/STATUS.md`, session 14]. The
estimator ran a 2022 OpenROAD, while LibreLane 3.1.0rc1 pins OpenROAD 26.4; the old build
mis-modelled Metal1 capacity, and its calibration on builds #3 and #4 covered only what those
builds exercised. **A local estimate is valid only for the tool version and settings it was
calibrated on.** OpenROAD 26.4 is now installed locally, so local builds run the CI flow.

*Many variants at once.* With the owner's standing permission for one branch,
`explore-routing` [57bef24], a workflow builds a matrix of configurations in parallel, each a
full flow on its own GitHub runner, with the metrics as check annotations. Round 3 found the
cause (`docs/STATUS.md`, session 15): with logic to the right of DMEM, global routing sent nets
across the macro; with **both SRAMs at the right end**, the variants reached 0 violations (flop
register file: 12 iterations, 185 min). The obstruction only added shorts and was removed. A
layer derate of 0.20 was fastest; the 0.30 default also routes (session 16).

### 6.4 LVS: decap fillers on signal wires

Every build that finished routing then failed LVS. The cause was real shorts [e8020fc, merged
5efcc56]: fill insertion runs after detailed routing and puts decap cells, whose Metal1 supply
fingers cover most of the cell height, into empty sites, and with Metal1 now routed many empty
sites had signal wires over them. VPWR, VGND and about 2,600 signal nets were merged. A new
plug-in step, `Project.ClearFillers` (`odb_fill_clear.py`), checks each filler against signal
Metal1 grown by the Metal1 spacing and replaces clashing ones with the widest clear decap or a
plain filler: 4,497 of 16,608 decaps were swapped, and Netgen reported "Circuits match
uniquely" (45,596 devices, 45,338 nets).

### 6.5 Timing: -8 ns the flow did not see

With LVS clean, the slow corner missed setup by **8.09 ns** at 3,514 endpoints (typ +1.21 ns,
fast +6.66 ns) [e8020fc], although the resizer had reported +0.055 ns after clock-tree
synthesis. The cause was the parasitic estimate [fa41e4f]: before routing, wire load came from
the tech LEF, 0.07-0.09 fF/um, against 0.19 fF/um in the routed SPEF (resistance about 2.5x),
so repair sized long nets for half their load. The fix is configuration only: `LAYERS_RC`
calibrated to the SPEF, `MAX_TRANSITION_CONSTRAINT` 1.0, and design and timing repair after
global routing. On a GitHub runner (round 7, variant F_all) the full flow passed with setup
+0.22 ns at every corner and hold +0.019 ns in 151 min (`src/config.json`); that variant became
main. Cycle-exact RTL restructurings of the worst paths (a registered one-hot pin select, for
one) were prepared and verified in parallel as a reserve [86f0ddc, branch only]; main did not
need them.

### 6.6 The latch register file, and what was not done

Before the floorplan change, a local build of main failed detailed placement: about 3,600 hold
cells went into regions already packed to 85.6% (`docs/STATUS.md`, session 13). The owner's
idea, a latch register file (Ibex style, one clock gate per word), cut synthesized area 20%
[ee3c1d2], made placement converge on main and on three perturbed netlists (hold cells 3,600 ->
1,600) and routed in CI in 91 min (session 15), but made the slow corner worse (538 vs 65
failing endpoints mid-flow), and its clock-gate cell is on the PDK's exclude list. With the
final floorplan and RC the flop design placed, routed and met timing in every build, so the
latch version stays **merged but off** (`MT_RF_LATCH`): a measured reserve, not needed.

FIFO depth 2 and three ports were measured but not applied: by the owner's rule [2344213] a
failing physical fix first gets a study of everything that keeps the feature set, and only the
owner decides a cut. **No feature was cut**; the RTL in the layout is the verified RTL.

### 6.7 Power grid and IR drop

The 2P_64x32 macros first planned for the register file failed CI's power-grid check
[31faf81]; the register file became flip-flops. The 1P macros pass, but the in-flow IR-drop
report stops with PSM-0069: our VPWR stripes cross a Metal4 obstruction band in the SRAM LEF
(macro y 39.085-45.205), and KLayout finds **0 um^2 of Metal4 in the SRAM GDS** inside all 32
band rectangles [940e3dd; `verif/irdrop/README.md`]. VGND is fully connected and LVS matches
every power pin, so the owner turned the report off with that reason in the configuration
[1cd0faa], and IR drop is analysed separately.

`verif/irdrop/run.sh` builds an OpenROAD database from the final DEF with a patched SRAM LEF
(the PDK LEF minus exactly those 32 rectangles), reads the routed SPEF and runs PSM for 3
corners x 2 activities x 5 supply-entry models, 30 cases [940e3dd; results in `docs/STATUS.md`,
session 18 and the 2026-12-16 write-up entry]. All 30 report both nets fully connected. The worst total (VPWR drop plus VGND
bounce) is **2.77% of VDD**, at the fast corner with a stress activity (every net toggling in
20% of cycles, both SRAMs at their highest access energy every cycle) and power entering from
one tile edge only; at the typical corner with default activity and both stripe ends fed it is
0.55%. A common static sign-off rule is 5%. Not modelled: the resistance of Tiny Tapeout's
power switch.

With the patched LEF the in-flow IR-drop report also runs and passes locally (worst 0.52 mV
VPWR, 0.89 mV VGND at typ, with the flow's own supply model), with routing, LVS, antenna and
timing unchanged [e755be6]. Adopting it on main is an owner decision; a CI check of that build
is in progress: **TODO**.

## 7. FPGA flow and demo-board loader

`fpga/` wraps the unchanged chip RTL for the Real Digital Boolean Board (Spartan-7 XC7S50):
block RAM behaving like the IHP SRAM wrapper, an MMCM making 60 MHz (50 MHz option), and a
UART-to-SPI bridge so `tools/mtload` loads programs over USB [7141c5e, 33d3207].

**Timing.** With Vivado's default flow the longest path (a port's CFG register, the pin-mux
claim chain, a `uo_out` read-back, the input select and the WAIT decision: 41 logic levels,
21.3 ns) missed 60 MHz by 4.8 ns. `fpga/build.tcl` closes it without touching the chip:
retiming and aggressive optimise, place and route directives [afeee51]. At 60 MHz the margin is
small (setup +0.038 ns, hold +0.036 ns) and placement-dependent, so the script tries up to five
placement strategies; 50 MHz has +0.717 ns [394fbd5; `fpga/README.md`]. Both bitstreams are
built (5,801 LUTs, 17.8%; 3 block RAM tiles). Because retiming moves flip-flops,
`fpga/sim/netlist-test.sh` runs the chip suites on Vivado's netlist: on the 60 MHz netlist all
ten pass, plus the wrapper bench.

**Pins.** Our first pin file, written from memory, was wrong (11 pins were display pins, 5 did
not exist); the build refused to run until it was checked [33d3207]. Every pin is now checked
against Real Digital's constraints file, schematic and manual, recorded by SHA-256 [10bd4d1].
The default map uses Pmods A and C, where the documents agree; for the adjacent Pmod B they
disagree on four pins, so a 36-LUT pin-finder bitstream settles it on the board first [aca2ac7].
**Logic-analyzer grouping:** in every map the first Pmod carries `uo_out[0..3]` and
`uio[0..3]`, all the pins eight demos use, so one 8-channel analyzer connector covers them; the
second carries the WS2812 and 1-Wire pins [`fpga/README.md`]. On hardware: TODO.

**Demo-board loader** [9d368fa]: MicroPython firmware for the demo board's RP2350 bridges
USB serial to SPI; 14 tests run it under CPython against a fake board and a debug-port
model. On a real board: TODO (`tools/mtload/README.md`).

## 8. Limitations and future work

**Port limitations found by writing drivers** (the test of "no protocol-specific hardware"):

1. **No timed direction switch for a bidirectional pin.** SWD stops SWCLK and rewrites CFG at
   each turnaround [fd7fa81].
2. **The CRC unit sees every sub-bit**, so with multi-sub-bit encodings (WS2812, 1-Wire) it
   cannot run on the bus port; 1-Wire uses a spare port or C [57f8587].
3. **No TX underrun flag**; WS2812 infers underrun from "busy" at the frame's end [57f8587].
4. **Every sample is pushed**: a 1-Wire slot puts 14 samples into the 4-deep RX FIFO.
5. **No shifting on an external clock**: PS/2 is bit by bit in C (fine at <= 16.7 kHz); SPI and
   I2C target roles need it (below).
6. **No carrier gating**: NEC bursts are whole carrier periods (552.3 us for 562.5 us). One
   pending `OUT_AT` per port; an armed `START_AT` holds back already-queued words.
7. The clock stops between words when the width changes; I2C clock stretching is detected but
   not followed; PERIOD, WIDTH and bit order must not change during a transfer.

**External-clock target roles (preliminary, not merged).** On branch
`worktree-agent-a33f4ade4c908f1b0` [28ee3e4, 368c4fc]: `CFG[21]` shifts on another pin's edges,
`CFG[22]` detects I2C START/STOP, with clock stretching. An SPI target in all four modes and an
I2C target at three speeds pass on the full chip on both simulators, with sigrok checks; RTL
lockstep 42/42; +0.14% synthesized area [690cec9, 784df40]; GPU fuzz of 100,000 programs with
0 disagreements [49458c1]. With the final configuration it routes and passes LVS but misses
timing (slow setup -0.87 ns, hold -0.14 ns; `docs/STATUS.md`, session 18). The cycle-exact
registered pin select is applied to its clock pin too [009fe08]; the regression and formal pass
on it, the full build is running: **TODO**. Merging is the owner's decision.

**Other limits.** IMEM is 4 KB (largest program 3428 B). Not done: line coders (NRZI, bit
stuffing, Manchester), clock recovery, USB low speed, CAN. Nothing is verified on hardware.

## 9. How AI assistance was used

This project was built with **Claude Code** (Anthropic's coding agent) as the main engineering
assistant. TODO(owner): confirm or adjust.

**What Claude Code did.** It drafted the design document and plans and wrote most of the RTL,
models, C runtime and drivers, benches, formal harnesses, scripts and documentation, including
this draft. It ran the tools and wrote measured numbers into commit messages and
`docs/STATUS.md`. A main session planned, reviewed and merged; independent tasks went to
parallel agents, up to six at once, each in its own git worktree and branch (`docs/STATUS.md`,
sessions 8-18), and chip builds to a matrix of GitHub runners (6.3). A branch was merged only
after its tests passed on main's code. All state lives
in the repository (`CLAUDE.md`, `docs/STATUS.md`, plans), because agents do not remember
between sessions.

**What the owner decided** (`CLAUDE.md`, `docs/STATUS.md`): the approach (C only); each plan;
the area fix from the measured table [bc69a42]; the latch register file as an idea [5b9d5d4];
that **no feature is cut** without a same-feature study and the owner's own decision [2344213],
which kept all four ports and the FIFO depth through two routing failures; the final chip
configuration and its push to main, including turning the in-flow IR-drop report off [1cd0faa];
the bit-order rule [b78705f]; every download,
with failed ones reported rather than worked around [528ca91]; installing Vivado [3ce9470];
explicit permission for every GitHub action, with one standing exception for the
`explore-routing` branch [57bef24]; commits under the owner's authorship only (this section is
the disclosure instead); and the checks only a human can do on hardware.

**Where the AI got things wrong, and what caught it:**

- **Trusting estimates outside their calibration.** The local estimators ran a 2022 OpenROAD,
  not the version CI pins; calibrated on two CI builds, they were trusted for a new kind of fix
  (Metal1 routing) that the old version mis-modelled, and CI build #5 showed it (6.3). Earlier,
  the area estimate was taken as a proxy for "will route" (build #4 showed it is not), and later
  the flow's own pre-route timing (+0.055 ns) hid an 8 ns miss caused by its wire-load estimate
  (6.5). Lesson: before trusting an estimate, check what it was calibrated on.
- **Runs tied to a session.** Reboots repeatedly killed long runs (sessions 10-12). The owner's
  rule since: every long run goes through `scripts/detach.sh`, which logs to `runs/`, writes a
  `.done` file with the return code and keeps an index the next session reads first [721942b].
  A reboot still kills running jobs, but none is lost silently.
- **Oversubscription.** Parallel agents each sized jobs to the free cores (load 30-46 on 24
  cores); fixed with a per-agent budget (`docs/STATUS.md`, session 8).
- **Ideal benches.** The I2C benches had instant rising edges, so presets that broke the spec
  on a real bus passed every test; a review found it (4.2, 5.8).
- **Bench bugs that looked like chip bugs.** A real-time NEC test hung because the IR receiver
  model reacted to the debug port's MISO [780dbae]. This and the other bench bugs were explained
  before any RTL change; real bugs were also found (5.6), so "it is the bench" was never assumed.
- **Small slips.** A mutation helper left a planted bug in place; the system tests caught it
  [1a70fd4]. The FPGA pin file was first written from memory (7).

The rule we followed: trust nothing on one check, and put only numbers written down by a tool
run, with their commit, in this document.

## 10. How to reproduce

```bash
scripts/setup-tools.sh            # all tools into tools/ (no system installs, no sudo)
source scripts/env.sh
scripts/run-tests.sh              # every suite in parallel; SIM=verilator or SIM=both
python -m pytest model/tests      # ISS, C runtime, GPU model cross-check
make -C formal; make -C formal rvfi
formal/port_mutants.sh            # 11 injected port bugs, each must fail
scripts/arch-test.sh              # riscv-arch-test RV32E (setup: verif/arch-test/README.md)
python model/gpu_port_fuzz.py --seeds 100000 --batch 50000 --check 10000   # CUDA GPU
scripts/gl-test.sh <netlist.v>    # gate-level suites;  scripts/eqy.sh <netlist.v>
python3 verif/analog/run.py       # ngspice I2C pad check (IHP PDK models)
scripts/coverage.sh; scripts/mutation.sh
scripts/harden-local.sh           # full LibreLane flow locally (OpenROAD 26.4, as CI)
verif/irdrop/run.sh <run dir>     # IR drop on a finished layout, 30 cases
make -C sw build/all_four.elf
```

Single demos: `make -C test TB=tb TESTS=test_protocols` (also `test_i2c`, `test_all_four`,
`test_jtag_swd`, `test_sniff`, `test_ws2812`, `test_onewire`, `test_ps2`, `test_nec_ir`,
`test_dmx512`). FPGA: `fpga/README.md`. Loader: `tools/mtload/README.md`.

## Appendix: TODO list for the final version

- IR drop in the flow: CI result of the build with the patched SRAM LEF and the in-flow report
  on (6.7); then the owner decides whether main adopts it.
- External-clock target roles: full build with the registered clock-pin select [009fe08]
  (timing at all corners); merge or not (owner).
- Analog: confirm the `uio` pad type on the shuttle actually used; the 100-220 Ohm series
  resistor for the 400 kHz minimum fall time is not simulated.
- FPGA: pin finder on the board (Pmod B), hardware demo. Demo board: VERIFY list on hardware.
- Team names; owner review of section 9.
