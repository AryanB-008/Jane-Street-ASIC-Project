# Metronome: a protocol emulator you program in C

Write-up for the Jane Street protocol emulator ASIC competition. Draft of 2026-12-14.

Target: IHP SG13CMOS5L through Tiny Tapeout, 8x4 tiles. Repository layout and commands:
`CLAUDE.md`. Datasheet: `docs/info.md`. Design doc: `docs/superpowers/specs/`.

Conventions: every number has its source in brackets, a file or a commit hash (`git show
<hash>` prints the measurement in the commit message). Results from work branches that are
not merged into `main` yet are marked **preliminary** and cite the branch. Anything not
measured yet is marked **TODO**.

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
   start-up code `sw/lib/crt0.S`.
2. **No protocol-specific hardware.** The ports shift, time and compute CRCs; they do not
   know what a UART is. Ten protocols (section 4) are each a C file in `sw/lib/`, all on the
   same port hardware. Each new driver was also a test of this rule; where it showed, the
   limitation is listed in section 8.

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
edge, so every data bit is sampled at its middle with no C code in between. Before this
upgrade the C code had to write `START_AT` within one bit time and a back-to-back echo in
one thread needed P of about 200 to 256 clocks; now it works at **P = 22** (8N1), measured on
the ISS and confirmed on the full chip at P = 22 and 34 [a014200; `docs/STATUS.md` log
"cheap port upgrades"].

**Multi-pin protocols are several ports started on the same cycle.** I2C: one open-drain port
shifts the SCL waveform as data, a second shifts SDA a fixed number of cycles later;
START/STOP are `OUT_AT` level changes. JTAG: port A drives TCK and TDI and samples TDO, port
B shifts TMS; `jtag_goto()` finds the shortest TMS path to any TAP state [fd7fa81]. SPI CS#
can be a second port whose `OUT_AT` drops it exactly P cycles before the first SCK edge.

## 4. Protocols demonstrated

All results are RTL simulations of the whole chip (`tt_um_metronome_protocol_emu` with the
IHP SRAM behavioural models), with the C program loaded through the SPI load port by
`tools/mtload`, as on silicon. Each wire is checked by **at least two independent oracles**:
a cocotb device model acting as the far end (`test/models/`), and **sigrok**'s protocol
decoders (sigrok-cli unmodified) run on a per-cycle recording of the pads
(`test/sigrok_decode.py`). Neither shares code with the chip, the ISS or the C drivers.
Protocols with real-world time limits (WS2812, 1-Wire, PS/2, NEC, DMX512) are recorded with a
60 MHz time base so sigrok judges real microseconds. Gate-level runs: section 5.7. Hardware:
TODO.

### 4.1 Summary

.text of each example after `-flto`, measured with `riscv-none-elf-size` on `main` at 9eb4f7b
(IMEM is 4096 B; data and constants live in DMEM, `sw/lib/link.ld`):

| Protocol | Driver | Example (.text) | Checked by | Source |
|---|---|---|---|---|
| UART TX/RX | `uart.c` | uart_hello 940 B, uart_echo 2580 B | model, sigrok `uart` | 08146ce, 2567cf3, a014200 |
| SPI controller, modes 0-3 | `spi.c` | spi_flash 1560 B | NOR flash model, sigrok `spi` | 20f6a8b |
| I2C controller, 100/400 kHz | `i2c.c` | i2c_eeprom 2581 B | 24C02 model, UM10204 timings, sigrok `i2c` | 954fd9e |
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
8E1, 8O2 and 5N1 with random text; RX + echo with a background thread and in the caller's
thread; framing, parity and +-4% baud errors detected.

**SPI** [20f6a8b]: `spi_flash.c` against a 25-series NOR flash model (JEDEC ID, page program,
status polling, read back) in all four modes, with CS# by GPIO and by a second port's
`OUT_AT`; with CS# by port the first SCK edge must come exactly the programmed number of
cycles after CS# falls.

**I2C** [954fd9e; `test/test_i2c.py`]: `i2c_eeprom.c` against a 24C02 model on an open-drain
bus: NACK on a missing address, page write, acknowledge polling, random read with repeated
START, sequential read. The bench checks that no pad drives 1 and measures the UM10204
table 10 timings at 100 and 400 kHz.

**JTAG** [fd7fa81; `test/test_jtag_swd.py`]: chain enumeration by IDCODE, total IR length,
BYPASS test, an IR scan ending in Pause-IR, at TCK = clk/8, /13, /40; sigrok must agree with
the model on every TAP state and IR/DR bit string. **SWD** [fd7fa81]: switch sequence, DPIDR,
power-up, a word written to target memory and read back, then a deliberate FAULT,
STICKYERR, ABORT and recovery; injected WAIT answers, a bad parity bit, a target that never
got the switch sequence. All 10 JTAG/SWD tests pass.

### 4.3 Five more: WS2812, 1-Wire, PS/2, NEC IR, DMX512

**WS2812** [b077d25; `test/test_ws2812.py`]: each LED bit is 3 port sub-bits of 25 cycles
(1 -> 110, 0 -> 100), one colour byte per 24-bit word: T0H 0.417 us, T1H 0.833 us, bit
1.25 us at 60 MHz, frames back to back, 80 us reset. The chain model checks datasheet
tolerances, the bench every edge to the cycle.

**1-Wire** [57f8587; `test/test_onewire.py`]: a slot is 14 sub-bits of 5 us on an open-drain
pin; reset is two `OUT_AT`s (500 us low), the presence pulse is timed by the WAIT watcher.
READ/SKIP/MATCH ROM, CONVERT T, READ/WRITE SCRATCHPAD, Dallas CRC8 both in software and on a
spare port's CRC unit with no pins. Also tested: no device on the bus.

**PS/2 keyboard host** [edd09d4; `test/test_ps2.py`]: the keyboard model clocks at 12.5 kHz
and at the limits (10 and 16.7 kHz). Checked: the program's results (scan codes, answers to
0xED, 0xF2, 0xEE, 0xFF, a parity error it must see and the 0xFE resend it must send); the
model's host-side timing (CLK held low >= 100 us before request-to-send, DATA changes only
while CLK is low with >= 5 us setup, no pad ever drives 1); sigrok's `ps2` decoder, which
only decodes device-to-host, so host frames are blanked in its copy.

**NEC infrared** [edd09d4, 780dbae; `test/test_nec_ir.py`]: thread 0 sends frames and
repeat codes with a 38 kHz carrier (duty 1/3); thread 1 decodes the receiver output from
sniffer time stamps, so the chip hears itself through a model of an IR receiver module. The
model checks carrier frequency and duty on every pulse, every burst start exactly on the
562.5 us grid (to the cycle), and the 108 ms repeat spacing; sigrok's `ir_nec` decodes both
the LED pin (with its carrier demodulator) and the receiver line. A remote model drives the
chip with +-8% and +-4% jitter, extended addresses, repeat codes and a broken frame. One test
runs in real time (7.35 M cycles); the others divide every time by 16.

**DMX512 TX** [edd09d4; `test/test_dmx512.py`]: one full packet (512 slots) and two short
ones the driver must pad to the 1204 us minimum BREAK-to-BREAK time. The receiver model
checks E1.11 limits and exact values (BREAK 120.000 us, MAB 12.000 us, no gap between
slots); sigrok's `dmx512` decodes every slot; the BREAK times the program reports are
checked against the pad edges. 1.5 M cycles.

### 4.4 The chip debugs its own bus, and runs protocols side by side

**Sniffer** [3b578e5; `test/test_sniff.py`]: in `sniff.c`, thread 0 sends UART text while
thread 1 captures the same pin through port 1 and decodes the bytes from the edge times
alone, in C. The captured edges must equal the pad waveform exactly (pad edge = word time +
1); a forced overflow at P = 6 must set `RX_OVERFLOW`. Cost: a 2:1 mux in front of the RX
FIFO, no new registers (estimated utilization 66.3% vs 66.4%) [3b578e5]. NEC RX reuses it.

**Four at once** [e2d6cd4; `test/test_all_four.py`]: UART, SPI flash, I2C EEPROM and a GPIO
blink run on four threads from a common start cycle. After checking each protocol with
models and sigrok, the test runs each protocol alone and requires every pin change to
happen **at the same picosecond** as with all four running: 143 UART, 874 SPI, 518 I2C and
41 blink pin changes, all identical. A blink delayed by 4 cycles only when thread 2 runs is
caught. Building this demo found a real driver bug: the UART receiver re-armed its
start-bit watcher about P/2 late, and the error accumulated until byte 5 was off by a bit
[e2d6cd4].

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
every port is idle [b3556a1]. Random programs (`model/metronome/rgen.py`, built from
"atoms" so every program terminates): core 2000/2000 [9f3e9f3], with timed ports 3000/3000
and 6000/6000 [b3556a1]. Directed lockstep found real bugs: a TX word pushed in the cycle a
transfer started was sent twice [bfd1dc6]; the ISS did not model `GPIO_IN` reading back
output pins [7d79a63].

`model/metronome/gpu_iss.py` is a second ISS written separately in PyTorch and vectorised
over thousands of programs, so the Python ISS is not the only judge. Ports: 100,000 programs
x 6000 cycles in 320 s, 10,000 cross-checked, **0 disagreements** on all state and a hash of
every pad every cycle [fbaeb48]. After the port upgrades: 100,000 programs, 500 cross-checked
every cycle, 0 disagreements, 159/159 port features hit; the seeds that cover them run in RTL
lockstep on every regression [b90cfe0]. It found one specification gap (PERIOD changed during
a timed WAIT), now a documented software rule [59c414d].

### 5.2 Two simulators that must agree

Every cocotb bench also runs under Verilator (`SIM=verilator`, or `SIM=both` for each suite
on both) [034ba7d, merged 14244cc]. All 32 suites passed on Verilator with the same test
counts as on Icarus; full-chip suites ran 3 to 6 times faster (e.g. UART echo 139 -> 28 s)
and the real-time NEC test takes 75 s instead of 16 to 34 min (`docs/STATUS.md`). Icarus stays
the default and the reference for X propagation, since Verilator is 2-state. The routing-fix
merge was verified with the full regression on both simulators [b19f3e1], and main after it
on Verilator [9eb4f7b]. The second simulator found two bench bugs and no RTL bug: a model
that released a pin to `z` lost it in a 2-state simulator, and a test changed SCK and MOSI in
the same time step, which the two simulators order differently [034ba7d].

### 5.3 Device models and sigrok as third-party oracles

Each device model is tested against a bit-banged Python controller, including error cases
[af74e07, fd7fa81]; the sigrok path is tested on hand-built waveforms first [7c2ef47].
Three sigrok decoder bugs (`ps2`, `dmx512`, `ir_nec`) are worked around and documented in
the benches.

### 5.4 Formal verification

SymbiYosys (`formal/`, `make -C formal`, `make -C formal rvfi`):

- **riscv-formal 44/44** on `mt_core` [f1c74a1], thread 0 against the spec with threads 1-3,
  memory and debug inputs unconstrained. Its one bug was in our RVFI adapter [11f8c91].
- **Property proofs** (BMC + unbounded): thread isolation, SPI debug port, MMIO, CRC against
  a differently written reference [f3dbe28], SRAM register file equal to the flop one.
- **Timed port** [d9b243d]: a shadow model from the ISS rules; OUT_AT exact, START_AT never
  early, FIFO no loss/duplicate/reorder, bit timing without gaps, WAIT returns the true event
  cycle; sniffer properties [3b578e5]; start on event arms E + P, a late `OUT_AT` acts next
  cycle even at the 2^31 wrap edge (an RTL fix; the formal assumption that hid this corner
  was removed) [c332cff].
- **Pin mux**: at most one driver per pad, lower port wins, open-drain never drives 1.
- Injected bugs: port formal caught 11/11, pin-mux formal 4/4 [af4e108].

**riscv-arch-test** [2780b68; `verif/arch-test/README.md`]: the official RV32E `E` suite
passes on both the ISS and the RTL core, **39/39 tests, 156/156 checks**, against QEMU
reference signatures (Sail is not installed). A changed expected word and a mutated `sra`
are both caught.

### 5.5 Coverage and mutation testing (preliminary, not merged)

On branch `worktree-agent-a822426bb26536412`. Round 1 [`mutation/RESULTS.txt` at 21873e4]:
Verilator coverage of the regression **line 99.6%, toggle 88.2%, expression 94.6%**; mcy
mutants (199 per module) killed by RTL-vs-ISS lockstep or, for survivors, the full-chip
suites; survivors of both go to a Yosys equivalence proof. The survivors pointed at four
test gaps, and four new test files were written for them: illegal encodings, thread restart,
a pin-conflict matrix, and the debug port on all four threads. They found no RTL bug.

Round 2 re-tests the same mutants with the new tests (summary per module in
`mutation/work2/<module>/run.log` in that worktree, not yet committed; draft
`mutation/RESULTS.txt` at 31d8294):

| Module | Round 1 kill rate | Round 2 kill rate | Excl. proved equivalent | Not proved |
|---|---|---|---|---|
| mt_alu | 93.5% | 95.0% | 99.5% | 1 |
| mt_decode | 87.9% | 95.5% | 97.9% | 4 |
| mt_pinmux | 88.9% | 93.5% | 97.9% | 4 |
| mt_core | 84.4% | 92.0% | 97.9% | 4 |
| mt_port | 89.9% (before sniffer) | TODO (running) | | |

The remaining survivors are judged one by one in the draft: mt_alu's is a forced overlap of
two parallel-case arms that Icarus resolves by priority (Verilator catches three of that
kind); the decode, pinmux and core ones are illegal-only encodings, rare pin-claim
combinations, an unmapped MMIO address, and debug halts in one exact cycle relation. Coverage
re-run with all new suites: TODO.

### 5.6 What the checks caught

A list of real bugs is more honest than kill rates. RTL or ISS: double-sent TX word
[bfd1dc6]; ISS `GPIO_IN` readback [7d79a63]; late `OUT_AT` at the wrap edge [c332cff].
Drivers: UART re-arm P/2 late [e2d6cd4]; after start on event, a re-arm 15 cycles late for
a sender a few percent fast, caught by the full-chip baud-error test and fixed by placing the
WAIT store directly after the RX load [a014200]. Bench bugs, diagnosed before any RTL
change: 14 false lockstep mismatches from a cocotb write race [b3556a1]; the two Verilator
findings above; the gate-level register-file reset (5.7); and two NEC bench bugs (section
9).

### 5.7 Netlist checks: equivalence and gate-level simulation

Merged in 2214089. **EQY** (`scripts/eqy.sh`): RTL against the synthesized netlist, cells
read from Liberty, SRAMs black-boxed. On main's netlist **877 of 928 partitions are proved**
in 7.5 min; the 51 others are cut-point artifacts explained in the script header: 40 are two
unnamed copies of `mmio_addr[3:2]` made for the START_PC read port, 4 are SRAM enables whose
RTL net no longer exists, 7 are flops that drive output ports through a buffer [426fb22;
`docs/STATUS.md` log 2026-12-13].

**Gate-level simulation** (`scripts/gl-test.sh`): the full-chip cocotb suites on a netlist
with the PDK's cell and SRAM models, about 15 times slower than RTL. The register file has no
reset by design; RTL tests zero it from cocotb, so on gates the chip zeroes it itself. That
harness gap was the cause of the only gate-level failures seen. On the pre-merge netlist:
tt_top 1/1, system 12/12, uart_rx 1/1, uart_hello 8/8, i2c_400k 1/1, i2c_sim 2/2 pass
[a826dce; `docs/STATUS.md` log]. On main's netlist (36,014 cells) proto_uart_tx 2/2 passed
(4590 s) before a machine reboot stopped the rest (`docs/STATUS.md`, session 12). All suites
on gates, and both checks on the post-layout netlist: TODO.

## 6. Physical design

Die 1724.16 x 710.64 um (8x4 tiles); pins on the top edge. IMEM and DMEM are two IHP
`RM_IHPSG13_1P_1024x32` macros, about 23% of the die; their power hookup follows Tiny
Tapeout's `ttihp-cmos5l-sram-example` [07ae1dd]. This section is the hardest part of the
project so far, and is told in order, including the wrong turns.

### 6.1 Area: 90.9% -> 66%

CI chip build #3 **failed placement at 90.9% utilization** [177caca] although synthesis had
said 67.1% [db5bea5]. Its logs showed why: strategy "DELAY 4" added 11,487 buffers (~94k
um^2); reset-less flops got a tie cell each (~38k); hold repair added 5,773 delay cells
(~94k), mostly for paths 0.035 ns short, caused by a 0.25 ns clock uncertainty that also
applies to hold plus a 0.1 ns hold margin. (An earlier try with the register file in two
2P_64x32 SRAM macros failed CI's power-grid check, PSM-0069 [31faf81].)

To avoid a 40-minute CI run per try, `scripts/place-estimate.sh` reproduces the flow locally
through placement, clock tree and timing repair, calibrated on build #3 [11b8703]. A sweep of
37 configurations [5254db5] gave the owner a table; the chosen row (AREA 2 synthesis, clock
uncertainty 0.15 ns, hold margin 0.05 ns) estimated **66.4%**, setup slack +5.94 ns typical
and -0.13 ns slow corner [bc69a42]. The port upgrades later added 8,965 um^2 (+1.6%,
estimate 68.4%, slow-corner setup -0.005 ns) [9c81544; `docs/STATUS.md` log].

### 6.2 Then routing congestion

CI build #4 **placed successfully**, so the area fix worked, but GitHub cancelled it at the
6-hour limit inside detailed routing. Its global route had **Metal3 at 90.2%** (overflow
6,835 of 8,210), and detailed routing stalled between about 6,500 and 8,000 violations for
the rest of the run (`scripts/pe/route-sweep-results.md`). Metal3 is the only horizontal
signal layer by default: Metal1 is not routed, TopMetal1 is Tiny Tapeout's power layer and
routing is capped at Metal4. Our area estimate measured cell area only; it said nothing
about wires, which is how this got past it.

`scripts/route-estimate.sh` extends the local flow through global routing; against build #4
it gave Metal3 92.0% vs CI's 90.2% [f0d03dc]. `scripts/pe/hotspots.py` mapped the Metal3
demand back to RTL: register file 29%, ports 38% [b5577c4]. Following the owner's rule not to
cut features without a study (6.4), the sweep measured config and RTL options that keep every
feature, and some that do not, for information only. The best feature-preserving candidate
was a **latch-based register file plus automatic clock gating**: Metal3 77.5%, overflow
1,455 instead of 6,228 [f0d03dc]. Better, but not zero.

### 6.3 Finding the real cause: Metal4 shorts inside the SRAMs

A detail in the CI log did not fit: the violations that never cleared were **on Metal4**
(5,434 shorts in the last iteration), a layer global routing had put at only 37%. The local
detailed router was run on build #4's placement with the full power grid, and a new script,
`scripts/pe/drc_summary.py`, binned every violation by layer and position. After iteration
1, **12,417 of the 15,013 Metal4 violations lay inside the two SRAM footprints**: wrong-way
(horizontal) Metal4 segments, for example a debug-port net running 22 um across IMEM,
shorting with the macros' power columns and stripes [d9fb472;
`scripts/pe/route-sweep-results.md`, update 2026-12-13 afternoon].

The first idea, a Metal4 routing obstruction over the SRAMs, did **not** remove them: the
violations moved onto the obstruction. That pointed back upstream. The SRAM macro blocks
Metal1 and Metal3 completely, so over an SRAM there is no horizontal layer at all; a global
route that crosses an SRAM horizontally cannot be built. Global routing only produces such
routes when the Metal3 around the SRAM overflows and it is told to keep going anyway. The
stuck Metal4 shorts were a symptom of the Metal3 overflow, and the cure was overflow zero.

### 6.4 The fix: configuration only

Letting signals use **Metal1** as a second horizontal layer (`RT_MIN_LAYER` Metal1, clocks
kept on Metal2-4), plus the Metal4 obstruction over the SRAMs so nothing is routed there,
took the local global route of current main to **overflow 0** with Metal3 at 56.3% [d9fb472,
2876a18]. Detailed routing of build #4's placement then fell from 168,399 to 548 violations
in 13 iterations and was still falling (LibreLane allows 64; the local 2022 OpenROAD starts
almost twice as pessimistic as CI's: iteration 0 104k locally vs 58.5k in CI)
[`scripts/pe/route-sweep-results.md`, update 2026-12-14]. **No RTL changed.** The fix
was verified with the full regression on Icarus and Verilator, `make -C formal` 12/12,
riscv-formal 44/44 and the register-file equivalence benches [b19f3e1], merged as ee69fc8
and pushed with the owner's approval. Result of the CI chip build for ee69fc8: **TODO**
(pending). Precheck, timing at all corners and IR drop after routing: TODO.

**The latch register file, a measured reserve.** It was the owner's idea (Ibex style): the
60 register words in `dlhq_1` latches with one `lgcp_1` integrated clock gate per word. With
LibreLane's automatic clock gating it cuts synthesized area from 553,337 to 442,116 um^2
(-20%) [`scripts/pe/route-sweep-results.md`]. The `lgcp_1` cell is on the PDK's exclude
list; we found no documented defect (the list mirrors upstream defaults) and judged it
usable, with CI's DRC/LVS precheck as the backstop [ee3c1d2]. With Metal1 routing it also
reaches overflow 0, but its detailed routing converged worse (3,998 violations after 11
iterations vs 548 after 13 for the base design), so it is **merged but off** (define
`MT_RF_LATCH`, `test/run_regfile_latch.sh`), kept as an area reserve [2876a18].

**What was not done.** FIFO depth 2 and three ports were measured (the latter cut Metal3 to
75.8%) but not applied, because they cut features: by the owner's rule (`CLAUDE.md`, 2344213),
a failing physical fix first gets a wide study of everything that keeps the feature set
(flow settings, floorplan, power grid, cell choices, RTL restructuring), and only the owner
decides a cut. The study found a configuration-only fix, so no feature was cut. TSPC or
hybrid-latch flops were rejected earlier: they are not in the IHP library, and a different
flop has the same wires.

### 6.5 SRAM power findings

The 2P_64x32 macros failed CI's power-grid check [31faf81]. Our stripe script later turned
out to pair power stripes only at the 1P macros' 5.62 um pitch, not the 2P arrays' 8.84 um;
fixed in 989e426, but not proven to be PSM-0069's cause.

## 7. FPGA flow and demo-board loader

`fpga/` wraps the unchanged chip RTL for the Real Digital Boolean Board (Spartan-7 XC7S50):
block RAM behaving like the IHP macro wrapper, an MMCM making 60 MHz (50 MHz option), and a
UART-to-SPI bridge so `tools/mtload` loads programs over USB [7141c5e, 33d3207]. All tested in
simulation; Yosys estimates ~6.4k LUTs (20%) and 2 RAMB36 [33d3207]. The owner installed
Vivado on the build machine and approved downloading the board's official XDC to check our
pin file (`docs/STATUS.md`, session 11). Pin check, Vivado build and timing at 60 and 50 MHz,
hardware tests: TODO (the first Vivado runs were lost to a machine reboot).

**Demo-board loader** [9d368fa]: MicroPython firmware for the demo board's RP2350 bridges
USB serial to SPI; 14 tests run it under CPython against a fake board and a debug-port
model. On a real board: TODO (`tools/mtload/README.md`).

## 8. Limitations and future work

**Port limitations found by writing drivers** (the test of "no protocol-specific hardware"):

1. **No timed direction switch for a bidirectional pin.** SWD stops SWCLK low and rewrites
   CFG at each turnaround [fd7fa81].
2. **The CRC unit sees every sub-bit.** With multi-sub-bit encodings (WS2812, 1-Wire) it
   cannot run on the bus port; 1-Wire uses a spare pin-less port or C [57f8587].
3. **No TX underrun flag**; WS2812 infers underrun from "busy" at the frame's end cycle and
   can miss gaps of a few cycles [57f8587].
4. **Every sample is pushed**: a 1-Wire slot puts 14 samples into the 4-deep RX FIFO.
5. **No shifting on an external clock**: PS/2 is bit by bit in C (fine at <= 16.7 kHz).
   SPI and I2C target roles need this; see below.
6. **No carrier gating**: NEC bursts are whole carrier periods (552.3 us for 562.5 us;
   burst starts stay cycle exact). One pending `OUT_AT` per port (DMX blocks through the
   BREAK); an armed `START_AT` holds back already-queued words (`docs/STATUS.md`, X's entry).
7. Clock stops between words when the width changes; I2C clock stretching is detected but
   not followed; PERIOD must not change while a timed WAIT is armed.

The port upgrades removed three earlier limits: "start on event", "WAIT armed" status and
GPIO set/clear [9c81544].

**External-clock target roles (preliminary, not merged).** On branch
`worktree-agent-a33f4ade4c908f1b0` [28ee3e4, 368c4fc]: `CFG[21]` EXTCLK shifts on another
pin's edges, `CFG[22]` FRAME detects I2C START/STOP, with clock stretching. An SPI target in
all four modes and an I2C target at three speeds pass on the full chip, on both simulators,
with sigrok checks (C demos 324 B and 860 B); model 758 tests and RTL lockstep 42/42 pass;
+766 um^2 synthesized (+0.14%) but -0.25 ns worse slow-corner setup [690cec9, 784df40].
Formal and GPU fuzz re-runs were lost to a reboot; merging waits for the CI result of the
routing fix (TODO).

**Other limits.** IMEM is 4 KB (largest program 3428 B). Not done: line coders (NRZI, bit
stuffing, Manchester), clock recovery, USB low speed, CAN. Nothing is verified on hardware.

## 9. How AI assistance was used

The competition asks entrants to describe AI use. This project was built with **Claude Code**
(Anthropic's coding agent) as the main engineering assistant. TODO(owner): confirm or adjust.

**What Claude Code did.** It drafted the design document and plans and wrote most of the
RTL, models, C runtime and drivers, benches, formal harnesses, scripts and documentation,
including this draft. It ran the tools and wrote measured numbers into commit messages and
`docs/STATUS.md`.

**How the work was organised.** A main session planned, reviewed and merged. Independent
tasks went to parallel agents, each in its own git worktree and branch: drivers (WS2812 and
1-Wire; PS/2, NEC and DMX512), port upgrades, external clock, Verilator, gate level and EQY,
mutation, routing, FPGA. Up to six agents ran at once (`docs/STATUS.md`, sessions 8-11). A
branch was merged only after its tests passed on main's code, area was re-measured for RTL
changes, and no attribution lines were present. All state lives in the repository
(`CLAUDE.md`, `docs/STATUS.md`, plans), because the owner switches accounts and agents do not
remember between sessions.

**What the human owner decided** (`CLAUDE.md`, `docs/STATUS.md`, commit messages): the
approach (C only); approval of the design doc and each plan; the area fix from the measured
table [bc69a42]; the latch register file as an idea to try [5b9d5d4]; the rule that no
feature is cut without a same-feature study and the owner's decision [2344213]; the one
pre-approved push of the routing fix; installing Vivado locally [3ce9470]; that every GitHub
action needs explicit permission; that commits carry only the owner's authorship (this
section is the disclosure instead); the machine budget; and the physical checks only a human
can do (FPGA pins, demo board).

**Where the AI got things wrong, and what caught it:**

- **Machine oversubscription.** Each agent sized its own jobs to the cores free at that
  moment, so together they pushed the load average to 30-46 on a 24-core machine and slowed
  everything. Fixed with a fixed job budget per agent, set by the main session (`docs/STATUS.md`,
  session 8). Long runs were then started detached and saved their own results, after
  repeated machine reboots killed runs tied to a session (sessions 10-12).
- **Bench bugs that looked like chip bugs.** The real-time NEC test hung at 8.1 M cycles. The
  cause was the receiver-module model: it restarted its hold timer on any change of
  `uo_out`, including the debug port's MISO toggling while the test polled status, so its
  output never rose again and the chip correctly waited [780dbae]. Another NEC failure
  ("done = 0") came from the test reading DMEM while a thread ran, which the debug port
  forbids by design. Both were reproduced and explained before any RTL change; so were the
  gate-level and Verilator bench bugs (sections 5.2, 5.7). Real bugs were also found (5.6),
  so "it is the bench" was never assumed.
- **Proxy metrics.** The area estimate was trusted as a proxy for "will route"; build #4 showed
  it is not. The first routing candidate (latch register file) lowered the overflow but
  did not remove it; the cause was found only when the violations were binned by layer and
  position (section 6.3).
- **Small slips.** A mutation helper left a planted bug in place; the system tests caught
  it [1a70fd4]. The FPGA pin file was written from memory, so it is marked VERIFY and the
  build refuses to run until checked [33d3207].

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
scripts/place-estimate.sh out/pe  # local area/timing estimate; scripts/route-estimate.sh
make -C sw build/all_four.elf
```

Single demos: `make -C test TB=tb TESTS=test_protocols` (also `test_i2c`, `test_all_four`,
`test_jtag_swd`, `test_sniff`, `test_ws2812`, `test_onewire`, `test_ps2`, `test_nec_ir`,
`test_dmx512`). FPGA: `fpga/README.md`. Loader: `tools/mtload/README.md`.

## Appendix: TODO list for the final version

- CI chip build of ee69fc8 (routing fix): result, then precheck, timing at all corners, IR
  drop; post-layout netlist through `scripts/eqy.sh` and `scripts/gl-test.sh`.
- Gate-level: all suites on main's netlist (only proto_uart_tx finished).
- External-clock target roles: formal and GPU fuzz re-runs, then merge after the CI result.
- Mutation round 2: finish `mt_port`, fill in `mutation/RESULTS.txt`, merge; coverage re-run.
- Record `formal/port_mutants.sh` output on main in a commit.
- ngspice checks of I2C rise times.
- FPGA: pin check against the official XDC, Vivado build and timing, hardware demo.
- Demo board: VERIFY list on real hardware.
- Team names; owner review of section 9.
