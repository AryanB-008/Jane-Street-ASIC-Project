# Metronome: a protocol emulator you program in C

Write-up for the Jane Street protocol emulator ASIC competition. Draft of 2026-12-15.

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
the largest program (3372 B before the port upgrades changed `uart.c` [28b3339]). LTO
(`-flto`, plus `memset`/`memcpy`/`memmove`/`memcmp` in `sw/lib/mem.c`) saved 8 to 14% per
program [28b3339]; it also deleted write-only result buffers that the host reads by ELF
symbol, which `-fno-ipa-reference-addressable` prevents (`sw/tests/libc.c` fails without it).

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
became valid 1.19 us after SCL fell (maximum 0.9 us) and SCL was high for only 0.47 us (minimum
0.6) [`sw/lib/i2c.c` header]. The header now states eight timing rules that must hold for every
RC up to the spec's budget (300 ns at 400 kHz, 1 us at 100 kHz). They fit only with SCL 50% low
and a period of at least 156 cycles at 60 MHz, so the fast-mode preset runs at P = 164 cycles =
**366 kHz** and the standard-mode one at P = 640 = **93.75 kHz**; running below the mode's
maximum is always allowed. The test checks the rules by arithmetic and runs the EEPROM on a bus
model whose rising edges arrive 1.2 RC late; the same change fixed an early bus read-back in
`i2c_stop()` and a repeated START that did not wait for SDA to rise [5df4287]. Recommended
pull-ups: 4.7 kOhm (section 5.8).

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

Each remaining survivor is judged in `mutation/RESULTS.txt`: mt_alu's forces two parallel-case
arms on at once, which Icarus resolves by priority; the decode, pinmux and core ones are
illegal-only encodings, rare pin-claim combinations, an unmapped MMIO address and debug halts
in one exact cycle relation; mt_port's two are in the LSB-first receive mask and need a WIDTH
write during a transfer, which the software contract forbids. The port round also found a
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

**EQY** (`scripts/eqy.sh`): RTL against the synthesized netlist, cells read as logic from the
Liberty file, SRAMs black boxes on both sides. **All 927 partitions are proved** on an AREA 2
netlist of main, in 4.5 min with 3 jobs [c7e053b]. The plain name-matching flow proved 877 of
928; the other 51 were closed cause by cause, **without excluding any partition** (details in
the script header):

- *Register copies.* Synthesis re-made the registers that drive a register-array read address
  (`mmio_addr[3:2]`, the ports' FIFO read pointers) as 18 unnamed flops that EQY cannot match,
  so their value was free (45 partitions). `scripts/eqy_copies.py` finds each copy; a SAT proof
  with every flop output free shows it loads exactly what its original loads, so the two are
  equal from the first clock edge under reset; EQY then checks the netlist with each copy
  replaced by its original.
- *Two names for one output net* (`spi_miso`) were ordered differently on the two sides; the
  gate side hides the non-port name, and the port is still compared.
- *SRAM enables* (`A_WEN`/`A_REN`): the netlist derives them from logic behind other compared
  macro pins; `[partition] amend` gives those partitions that logic.

**Gate-level simulation** (`scripts/gl-test.sh`): the full-chip cocotb suites on a netlist
with the PDK's cell and SRAM models, about 15 times slower than RTL. The register file has no
reset by design; RTL tests zero it from cocotb, so on gates the chip zeroes it itself (that
harness gap caused the only gate-level failures seen). On main's netlist **9 of 10 suites
pass** (tt_top, system, uart_hello, uart_rx, spi, all_four, i2c sim, 400k, 100k), proto_uart_tx
passed in an earlier run, and proto_uart_echo had not finished (`docs/STATUS.md`, session 12b);
this predates the I2C preset change. Vivado's netlist passes all ten suites (section 7).
Post-layout netlist through both checks: TODO (needs a routed chip).

### 5.8 Transistor-level I2C pad check

Whether I2C works electrically depends on the pad and the pull-up, so `verif/analog/run.py`
simulates the PDK's own IO-cell netlists with its PSP103
transistor models in ngspice: 4, 16 and 30 mA pads x tt/ss/ff corners (25, 125, -40 C) x
pull-ups 1k-10k x bus capacitance 50-400 pF, 144 transients. Each is checked against the
UM10204 electrical limits and against our presets' timing, using the measured edges [228b909;
`verif/analog/README.md`, `results/summary.md`]. The rise is the RC, as expected. With the new presets every timing check holds up to
RC = 1.0 us at 100 kHz and RC = 235 ns at 400 kHz, where the binding check is our own SDA
sample point; this agrees with the arithmetic in `i2c.c`.

The finding that matters is the low level. Tiny Tapeout's IHP top level instantiates the `uio`
pins with the **4 mA pad** [a24ef5d], and that pad does not meet I2C's VOL <= 0.4 V at a 3 mA
sink at any corner (0.94 V typical; at ss it cannot sink 3 mA). It works when the pull-up
current is small: worst-case VOL is 1.08 V with 1k (never a valid low), 0.47 V with 2.2k and
0.22 V with 4.7k. Hence the recommendation in `docs/info.md`: **4.7 kOhm pull-ups**, 100 kHz on
a bus up to about 200 pF, 400 kHz only on a short bus (about 50 pF). The 16 and 30 mA pads
would meet the spec with 2.2k. Limits: lumped capacitance, no inductance, no Monte
Carlo; the pad type comes from the earlier IHP shuttle's top level.

## 6. Physical design

Die 1724.16 x 710.64 um (8x4 tiles); pins on the top edge. IMEM and DMEM are two IHP
`RM_IHPSG13_1P_1024x32` macros, about 23% of the die; their power hookup follows Tiny
Tapeout's `ttihp-cmos5l-sram-example` [07ae1dd]. This section is the hardest part of the
project so far, and is told in order, including the wrong turns. Status: no CI build has routed yet
(builds #4 and #5 timed out in detailed routing; section 6.6 has the current approach).

### 6.1 Area: 90.9% -> 66%

CI chip build #3 **failed placement at 90.9% utilization** [177caca] although synthesis had
said 67.1% [db5bea5]. The logs showed why: strategy "DELAY 4" added 11,487 buffers (~94k um^2),
reset-less flops got a tie cell each (~38k), and hold repair added 5,773 delay cells (~94k),
mostly for paths 0.035 ns short, because the 0.25 ns clock uncertainty also applies to hold.
`scripts/place-estimate.sh` reproduces the flow locally through placement and timing repair,
calibrated on build #3 [11b8703]. A sweep of 37 configurations [5254db5] gave the owner a
table; the chosen row (AREA 2 synthesis, clock uncertainty 0.15 ns, hold margin 0.05 ns)
estimated **66.4%** [bc69a42], 68.4% after the port upgrades [9c81544].

### 6.2 Then routing congestion

CI build #4 **placed**, so the area fix worked, but was cancelled at GitHub's 6-hour limit in
detailed routing. Its global route had **Metal3 at 90.2%** (overflow 6,835 of 8,210), and
detailed routing stalled between about 6,500 and 8,000 violations (`scripts/pe/
route-sweep-results.md`). Metal3 is the only horizontal signal layer by default (Metal1 is not
routed, TopMetal1 carries Tiny Tapeout's power). Our area estimate said nothing about wires.

`scripts/route-estimate.sh` extends the local flow through global routing (Metal3 92.0% vs
CI's 90.2% [f0d03dc]); `scripts/pe/hotspots.py` traced the Metal3 demand to the register file
(29%) and the ports (38%) [b5577c4]. Following the owner's rule (6.4), the sweep measured
options that keep every feature. The best was a **latch-based register file plus automatic
clock gating**: overflow 1,455 instead of 6,228 [f0d03dc]. Better, but not zero.

### 6.3 Finding the real cause: Metal4 shorts inside the SRAMs

The violations that never cleared in build #4 were **on Metal4** (5,434 shorts in the last
iteration), a layer global routing had put at only 37%. Running the local detailed router on
build #4's placement and binning every violation by layer and position
(`scripts/pe/drc_summary.py`) showed **12,417 of 15,013 Metal4 violations inside the two SRAM
footprints**: wrong-way Metal4 segments shorting with the macros' power stripes [d9fb472]. A
Metal4 obstruction over the SRAMs only moved them onto the obstruction. The SRAM blocks Metal1
and Metal3, so above it there is no horizontal layer; global routing crosses it horizontally
only when the Metal3 around it overflows. The shorts were a symptom of the Metal3 overflow.

### 6.4 The local fix: configuration only

Letting signals use **Metal1** as a second horizontal layer (clocks kept on Metal2-4), plus the
Metal4 obstruction, took the *local* global route of main to **overflow 0**, Metal3 56.3%
[d9fb472, 2876a18]; local detailed routing of build #4's placement fell from 168,399 to 548
violations in 13 iterations [`scripts/pe/route-sweep-results.md`]. No RTL changed. Verified with
the full regression on both simulators, `make -C formal` 12/12 and riscv-formal 44/44 [b19f3e1],
merged as ee69fc8 and pushed with the owner's approval. **In CI it failed** (6.6).

**The latch register file, a measured reserve.** The owner's idea (Ibex style): 60 register
words in latches, one integrated clock gate per word. It cuts synthesized area from 553,337 to
442,116 um^2 (-20%). Its clock-gate cell is on the PDK's exclude list; we found no documented
defect and judged it usable, with CI's DRC/LVS precheck as the backstop [ee3c1d2]. Its local
detailed routing converged worse than the base design (3,998 vs 548 violations), so it is
**merged but off** (`MT_RF_LATCH`) [2876a18].

**What was not done.** FIFO depth 2 and three ports were measured but not applied, because they
cut features: by the owner's rule [2344213], a failing physical fix first gets a wide study of
everything that keeps the feature set, and only the owner decides a cut. No feature was cut.

### 6.5 SRAM power findings

The 2P_64x32 macros failed CI's power-grid check [31faf81]. Our stripe script paired power
stripes only at the 1P macros' 5.62 um pitch, not the 2P arrays' 8.84 um; fixed in 989e426, but
not proven to be PSM-0069's cause.

### 6.6 CI build #5: the estimator was the wrong tool version

CI build #5 of ee69fc8 placed, then was cancelled at the 6-hour limit in detailed routing,
worse than #4 [`docs/STATUS.md`, session 14, 5fb4853; CI log `ci-logs/gds5_3_gds.txt`, kept
locally]. CI's global router gave Metal1 only 17,697 routing resources against Metal3's
199,636, and needed 102.5% of them; Metal3 was at 92.6% and total overflow 12,165 (#4: 8,210).
Detailed routing sat between 15,152 and 14,450 violations over its last eight iterations, about
13,900 of them Metal4 shorts, now on the obstruction over the SRAMs.

The fix had worked locally because the local flow was not CI's. Our estimators ran a 2022
OpenROAD build with their own Tcl, while LibreLane 3.1.0rc1 pins OpenROAD 26.4
[`docs/STATUS.md`, "Local full hardening"]. The old build mis-modelled Metal1: it showed overflow
0 where CI's version found Metal1 over capacity. Calibration against builds #3 and #4 covered
only what those builds exercised. **A local estimate is valid only for the tool version and
settings it was calibrated on.**

**Current approach.** OpenROAD 26.4 is now installed locally with the owner's approval, so the
full LibreLane flow runs here as in CI (`docs/STATUS.md`, session 13). Its first local build of
main stopped in detailed placement: the legalizer did not converge (256 violations) after hold
repair inserted about 3,600 delay cells into regions packed to 85.6%. CI #4 passed that step only
through a fallback, so it is borderline on every netlist. Two studies run in parallel, both
keeping every feature: a placement-margin fix (cell padding, routability mode, the latch
register file) checked on perturbed netlists (preliminary, WIP a54c9b3), and a routing fix tested
as a matrix of configuration variants on GitHub runners from the branch `explore-routing`
[57bef24] and reproduced locally on 26.4. Result, precheck, timing at all corners, IR drop:
**TODO**.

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
ten pass (system 12/12, uart_echo 10/10, all_four 5/5, ...) plus the wrapper bench.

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
lockstep 42/42; +0.14% synthesized area [690cec9, 784df40], but more wiring (local Metal3 57% ->
72%, `docs/STATUS.md`, session 12b), so merging waits for the routing decision (TODO).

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
sessions 8-14). A branch was merged only after its tests passed on main's code. All state lives
in the repository (`CLAUDE.md`, `docs/STATUS.md`, plans), because agents do not remember
between sessions.

**What the owner decided** (`CLAUDE.md`, `docs/STATUS.md`): the approach (C only); each plan;
the area fix from the measured table [bc69a42]; the latch register file as an idea [5b9d5d4];
that **no feature is cut** without a same-feature study and the owner's own decision [2344213],
which kept all four ports and the FIFO depth through two routing failures; that the placement
margin be made robust rather than passed by luck; the bit-order rule [b78705f]; every download,
with failed ones reported rather than worked around [528ca91]; installing Vivado [3ce9470];
explicit permission for every GitHub action, with one standing exception for the
`explore-routing` branch [57bef24]; commits under the owner's authorship only (this section is
the disclosure instead); and the checks only a human can do on hardware.

**Where the AI got things wrong, and what caught it:**

- **The wrong estimator version.** The local estimators ran a 2022 OpenROAD, not the version CI
  pins. Calibrated on two CI builds, they were trusted for a new kind of fix (Metal1 routing)
  that the old version mis-modelled; CI build #5 showed it (6.6). The mismatch surfaced only
  when a full local hardening failed on missing commands. Lesson: check the tool version before
  trusting an estimate outside what it was calibrated on.
- **Proxy metrics.** Earlier, the area estimate was trusted as a proxy for "will route"; build
  #4 showed it is not (6.2).
- **Runs tied to a session.** Machine reboots repeatedly killed long runs (Vivado builds,
  gate-level suites, formal and GPU re-runs; sessions 10-12). The owner's rule since: every long
  run goes through `scripts/detach.sh`, which logs to `runs/`, writes a `.done` file with the
  return code and keeps an index the next session reads first; `scripts/safe-to-restart.sh`
  tells the owner whether a restart would kill a job [721942b]. A reboot still kills running
  jobs, but none is lost silently.
- **Oversubscription.** Parallel agents each sized jobs to the free cores, pushing the load to
  30-46 on 24 cores; fixed with a per-agent budget (`docs/STATUS.md`, session 8).
- **Ideal benches.** The I2C benches had instant rising edges, so presets that broke the spec
  on a real bus passed every test; a review found it (4.2, 5.8).
- **Bench bugs that looked like chip bugs.** A real-time NEC test hung because the IR receiver
  model restarted its timer on any `uo_out` change, including the debug port's MISO [780dbae].
  This and the gate-level and Verilator bench bugs were explained before any RTL change; real
  bugs were also found (5.6), so "it is the bench" was never assumed.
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
scripts/place-estimate.sh out/pe  # local area/timing estimate; scripts/route-estimate.sh
make -C sw build/all_four.elf
```

Single demos: `make -C test TB=tb TESTS=test_protocols` (also `test_i2c`, `test_all_four`,
`test_jtag_swd`, `test_sniff`, `test_ws2812`, `test_onewire`, `test_ps2`, `test_nec_ir`,
`test_dmx512`). FPGA: `fpga/README.md`. Loader: `tools/mtload/README.md`.

## Appendix: TODO list for the final version

- Routing: a configuration that routes in CI within 6 hours with every feature
  (`explore-routing` variant matrix, local OpenROAD 26.4); then precheck, timing at all
  corners, IR drop; the post-layout netlist through `scripts/eqy.sh` and `scripts/gl-test.sh`.
- Placement: a robust legalizer-margin fix, checked on perturbed netlists and one full local
  hardening.
- External-clock target roles: formal and GPU fuzz re-runs; merge or not after the routing
  decision (owner).
- Gate-level on main's netlist: proto_uart_echo, and the I2C suites again after 5df4287.
- Record `formal/port_mutants.sh` output on main in a commit.
- Analog: confirm the `uio` pad type on the shuttle actually used; the 100-220 Ohm series
  resistor for the 400 kHz minimum fall time is not simulated.
- FPGA: pin finder on the board (Pmod B), hardware demo. Demo board: VERIFY list on hardware.
- Team names; owner review of section 9.
