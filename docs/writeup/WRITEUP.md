# Metronome: a protocol emulator you program in C

Write-up for the Jane Street protocol emulator ASIC competition, December 2026.

Target: IHP SG13CMOS5L through Tiny Tapeout, 8x4 tiles. Repository layout and commands:
`CLAUDE.md`. Datasheet: `docs/info.md`. Design doc: `docs/superpowers/specs/`.

Conventions: every number cites a file or a commit hash in brackets (`git show <hash>` prints
the measurement). Unmerged results are marked **preliminary**; what is still open is listed in the
appendix.

Team: Aryan Bansal, Akshay Burela, Raghav Aggarwal.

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
but do not know what a UART is. Thirteen protocols, plus SPI and I2C target (device) roles
(section 4), are C code on the same ports, three of them written after the chip was finished (4.6); each new driver tested this rule, and
its limits are listed in section 8.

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
60 MHz. A thread's next instruction reads its registers only after its previous one has written
them, so the pipeline needs **no forwarding, no hazard logic and no branch prediction**, and
single-port IMEM and DMEM see at most one access per cycle. The barrel also leaves room for a
registered register-file write: an entry changes one clock after the write-back stage, still
before its own thread can read it (proved, 5.4), at no cost in cycles (why: 6.8).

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
  previous cycle pushes `{level, NOW[30:0]}` into the RX FIFO [3b578e5];
- **external clock**, `CFG[21]`: the shifter steps on edges of an input pin instead of its
  timer, and `CFG[22]` detects I2C START/STOP, so the chip can be the device (4.5) [c4d0039].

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
echo in one thread now works at **P = 22** (8N1; before, about 200) [a014200].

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
(`test/sigrok_decode.py`; it has no 10BASE-T decoder, see 4.6). Neither shares code with the chip, the ISS or the drivers.
Gate-level: section 5.7. Not yet run on hardware.

### 4.1 Summary

The .text section of each example after `-flto`, i.e. the bytes it takes in the 4096 B IMEM (data and
constants live in DMEM, `sw/lib/link.ld`):

| Protocol | Driver | Example (.text) | Checked by | Source |
|---|---|---|---|---|
| UART TX/RX | `uart.c` | uart_hello 940 B, uart_echo 2580 B | model, sigrok `uart` | 08146ce, 2567cf3, a014200 |
| SPI controller, modes 0-3 | `spi.c` | spi_flash 1560 B | NOR flash model, sigrok `spi` | 20f6a8b |
| I2C controller, 93.75/366 kHz | `i2c.c` | i2c_eeprom 2536 B | 24C02 model, UM10204 timings with RC rise, sigrok `i2c` | 954fd9e, 5df4287 |
| JTAG host | `jtag.c` | jtag_idcode 2092 B | 2-device TAP chain model, sigrok `jtag` | fd7fa81 |
| SWD host | `swd.c` | swd_mem 2164 B | SWJ-DP + MEM-AP model, sigrok `swd` | fd7fa81 |
| WS2812 LED chain | `ws2812.c` | ws2812_chain 780 B | chain model, every edge to the cycle, sigrok `rgb_led_ws281x` | b077d25 |
| 1-Wire + DS18B20 | `onewire.c` | onewire_ds18b20 2496 B | DS18B20 model (Maxim timing), sigrok `onewire_link`/`onewire_network` | 57f8587 |
| PS/2 keyboard host | `ps2.c` | ps2_keyboard 1704 B | keyboard model, sigrok `ps2` | edd09d4 |
| NEC infrared TX + RX | `nec_ir.c` | nec_remote 2176 B | receiver-module and remote models, sigrok `ir_nec` | edd09d4, 780dbae |
| DMX512 TX | `dmx.c` | dmx_frames 996 B | E1.11 receiver model, sigrok `dmx512` | edd09d4 |
| SPI target, modes 0-3 | example only | spi_target 336 B* | SPI controller model, sigrok `spi` | c4d0039 |
| I2C target, stretching | example only | i2c_target 872 B* | I2C controller model with stretching, sigrok `i2c` | c4d0039 |
| USB low-speed device (keyboard) | `usb_ls.c` | usb_keyboard 4076 B | PC host model, sigrok `usb_signalling`/`usb_packet` | 9b4b2bf, dac7b6f |
| CAN 2.0A/B node, to 500 kbit/s | `can.c` | can_node 3900 B | bus model with other nodes, sigrok `can` | 4a2f5ec |
| 10BASE-T Ethernet, TX and RX | `eth10.c` | eth_udp 2728 B, eth_rx 3056 B | receiver and sender models, a second decoder, `tcpdump` | 66c7106, b81c2e7 |

\* measured on main at bec0be3, after the merge.

Also: the sniffer demo `sniff.c` 1324 B, and `all_four.c` (UART + SPI + I2C + blink) 3360 B. LTO saved 8 to 14% per program [28b3339]; `-fno-ipa-reference-addressable`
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
charging the bus capacitance C; it reaches a logic 1 only after 1.2 RC. Against that rise the
first presets failed the spec on a typical bus (2.2k x 100 pF): at 400 kHz SDA became valid
1.19 us after SCL fell (maximum 0.9 us). The `sw/lib/i2c.c` header now states eight timing
rules that must hold for every RC up to the spec's budget; they fit only with a period of at
least 156 cycles, hence P = 164 cycles = **366 kHz** and P = 640 = **93.75 kHz**. The test
checks the rules by arithmetic and runs the EEPROM on a bus whose rising edges arrive 1.2 RC
late [5df4287]. Recommended pull-ups: 4.7 kOhm (5.8).

**JTAG** [fd7fa81; `test/test_jtag_swd.py`]: chain enumeration by IDCODE, IR length, BYPASS,
an IR scan ending in Pause-IR, at TCK = clk/8 to clk/40; sigrok must agree with the model on
every TAP state and bit string. **SWD** [fd7fa81]: switch sequence, DPIDR, power-up, a target
memory word written and read back, then FAULT, STICKYERR, ABORT and recovery; injected WAIT
answers, a bad parity bit, a target that missed the switch sequence. 10/10 tests pass.

### 4.3 Five more: WS2812, 1-Wire, PS/2, NEC IR, DMX512

**WS2812** [b077d25; `test/test_ws2812.py`]: each LED bit is 3 port sub-bits of 25 cycles
(1 -> 110, 0 -> 100), 1.25 us per bit, frames back to back; every edge checked to the cycle. **1-Wire** [57f8587; `test/test_onewire.py`]: a
slot is 14 sub-bits of 5 us on an open-drain pin; reset is two `OUT_AT`s, the presence pulse is
timed by the WAIT watcher; ROM commands, CONVERT T, scratchpad, Dallas CRC8 in software and on a
spare port's CRC unit; also an empty bus.

**PS/2 keyboard host** [edd09d4; `test/test_ps2.py`]: the keyboard model clocks at 10, 12.5 and
16.7 kHz. Checked: scan codes, answers to 0xED, 0xF2, 0xEE, 0xFF, a parity error and the 0xFE
resend; the host-side timing (CLK low >= 100 us before request-to-send, no pad drives 1);
sigrok's `ps2` decoder for the device-to-host frames.

**NEC infrared** [edd09d4, 780dbae; `test/test_nec_ir.py`]: thread 0 sends frames and repeat
codes on a 38 kHz carrier; thread 1 decodes the IR receiver model's output from sniffer time
stamps, so the chip hears itself. Checked: carrier frequency and duty, every burst start on the
562.5 us grid to the cycle, sigrok's `ir_nec` on both lines, and a remote model with +-8%
jitter and a broken frame. One test runs in real time (7.35 M cycles).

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
running: 1,576 pin changes, all identical; a blink delayed by 4 cycles only when thread 2 runs
is caught. Building this demo found a real driver bug: the UART
receiver re-armed its start-bit watcher about P/2 late [e2d6cd4].

### 4.5 The chip as the device: SPI and I2C targets

Everything above makes the chip the controller, which owns the clock. A protocol emulator must
also play the device, which follows someone else's clock. With `CFG[21]` EXTCLK a port shifts on
edges of an input pin instead of its timer; CPOL/CPHA pick the sample and drive edges as in SPI
[`model/metronome/ports.py` docstring]. With `CFG[22]` FRAME, a data change while the clock is
high sets `STATUS[11]` START or `STATUS[12]` STOP and aborts the word. With the clock pin
open-drain, the port **stretches the clock**: after a drive edge that leaves it without a word
it holds SCL low, and lets go PERIOD/2 + 1 cycles after the next word's first bit is on SDA, so
the C code never misses a bit. The cost is 5 flip-flops per port, two CFG bits and a clock-pin
select; the counters, shifter, FIFOs and CRC are shared (+0.14% synthesized area [690cec9]).

The limits follow from the two-flop input synchronizer: each clock level must last at least 2
cycles, and from the controller's clock edge to our data change at the pad is more than 3 and
at most 4 cycles, so an SPI controller that samples half a period later needs a half period of
at least 6 cycles: **SCK up to about 5 MHz at 60 MHz**.

`spi_target.c` is a 16-byte register file behind an SPI target (write `[addr][data]`, read
`[0x80|addr][dummy][reply]`); `i2c_target.c` answers address 0x42 with pointer writes,
repeated-START and current-address reads, and a NACK for any other address. `test/test_targets.py`
runs them on the full chip against cycle-level controller models: SPI in all four modes at a
half period of 6 cycles and at 37; I2C at 400 and 100 kHz controller timing and at a faster
speed where the target must stretch. Checks: the controller's view against a register-file
model, the program's DMEM, sigrok's `spi` and `i2c` decoders, no pad ever driving 1, and the
I2C data set-up time. RTL lockstep, the GPU fuzz (100,000 programs including external-clock
sessions, 0 disagreements [49458c1]) and formal (5.4) cover the same rules.

### 4.6 Three protocols the chip was not designed for: USB, CAN, Ethernet

The hardware was finished and through the Tiny Tapeout flow when we asked whether it could also speak
low-speed USB, CAN and 10BASE-T. An early plan had assumed that they need line coders and clock
recovery in hardware. They did not: all three are C code on the unchanged chip.

**USB low-speed device** [9b4b2bf, dac7b6f; `test/test_usb.py`, `model/tests/test_usb_iss.py`]. A host's
bit clock is accurate to 0.05%, so over the longest packet (112 bits) the sampling point moves by less
than a tenth of a bit: one start on the first edge is enough. Two ports sample D+ and D- in 4-bit words;
in the 40 instructions each word lasts, one thread undoes NRZI and bit stuffing with a table look-up and
runs the CRC-16. The hard part is the answer, due 7.5 bit times after the host's packet: it is queued on
two more ports while the packet is still arriving, so only the check and the start remain. It answers in
at most 7.3 bit times. A model of a PC enumerates the device in the order Linux and Windows use and reads
its keys; the tests include a clock 0.25% off with 25 ns of edge jitter, damaged packets, lost
handshakes and resets. sigrok sees the same packets.

**CAN 2.0A/B node** [4a2f5ec; `test/test_can.py`, `model/tests/test_can_iss.py`]. One thread follows every
frame on the bus: it samples each bit through a timed port, corrects its clock on falling edges, removes
stuff bits, checks the CRC-15 with the port's CRC unit and drives the ACK bit in time. A second thread
sends, one bit at a time, and stops before the next bit if it loses arbitration. It works at 125, 250 and
500 kbit/s with clocks 1% apart, against a bus model with other nodes. At 500 kbit/s a thread has 30
instructions per bit and the tightest register write is 6 clocks early; at 1 Mbit/s 15 remain, and it
does not work.

**10BASE-T Ethernet** [66c7106, b81c2e7; `test/test_eth10.py`, `model/tests/test_eth10_iss.py`]. At 60 MHz a
Manchester half-bit is exactly three clocks, so two ports started on the same cycle drive TD+ and TD-. One
thread encodes the frame while it is sent (19 of the 24 instructions it has per 16 data bits), so the
largest standard frame fits. To receive, two ports take turns sampling 32 bits while a third time-stamps
edges, and the C code moves the sampling by one clock when the edges drift. With +-200 ppm clock difference
and +-5 ns jitter on every edge, 5000 shortest and 600 longest frames arrived without an error
(`model/eth10_rx_trials.py`); at +-8 ns some are lost. So it receives on a short, clean link; it is not a
standard-compliant receiver. sigrok has no 10BASE-T decoder: a receiver model written from the standard's
rules and a second, separately written decoder
(`model/tests/test_independent_decoders.py`) check the frames instead.

The three USB tests, two Ethernet tests (a frame sent, a frame received) and two CAN tests (every frame
type at 500 kbit/s, arbitration) also pass on the gates of the final layout and on the netlist of the
60 MHz FPGA build. On the final layout the two wires of each USB or Ethernet pair leave our block within
0.03 ns of each other (pads not included). None of the three has been tried on real hardware yet.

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
14244cc]. All 59 bench suites of the final version pass on both; full-chip suites run 3 to 6
times faster on Verilator. Icarus stays the reference for X propagation, since Verilator is
2-state. The second simulator found two bench bugs and no RTL bug [034ba7d].

### 5.3 Device models and sigrok as third-party oracles

Each device model is tested against a bit-banged Python controller, including error cases
[af74e07, fd7fa81]; the sigrok path is tested on hand-built waveforms first [7c2ef47].
Three sigrok decoder bugs (`ps2`, `dmx512`, `ir_nec`) are worked around and documented in
the benches.

### 5.4 Formal verification

SymbiYosys (`formal/`, `make -C formal`, `make -C formal rvfi`):

- **riscv-formal 44/44** on `mt_core` [f1c74a1; again on the final core of 6.8], threads 1-3, memory and debug inputs
  unconstrained; its one bug was in our RVFI adapter [11f8c91].
- **Property proofs** (BMC + unbounded): thread isolation, SPI debug port, MMIO, CRC against
  a differently written reference [f3dbe28], SRAM register file equal to the flop one.
- **Timed port** [d9b243d]: a shadow model from the ISS rules; OUT_AT exact, START_AT never
  early, FIFO no loss/duplicate/reorder, gap-free bit timing, WAIT returns the true event
  cycle, sniffer [3b578e5], start on event; a late `OUT_AT` acts next cycle even at the 2^31
  wrap (an RTL fix, after removing the formal assumption that hid it) [c332cff]. On the
  final design these port properties pass bounded model checking to depth 24, and the
  port cover checks reach every target.
- **External clock** [009fe08]: a spec model of the sample and drive edges, the
  sampled flag, START/STOP flags and the abort; stretch hold and release; covers for each
  role. Equivalence: the registered one-hot in-pin and clock-pin selects equal `pins[pin]`
  every cycle (BMC to depth 8 and a bounded proof to depth 12, both pass); BMC and cover of
  the external-clock properties pass.
- **Pin mux**: at most one driver per pad, lower port wins, open-drain never drives 1.
- Injected bugs: port formal caught 11/11, pin-mux formal 4/4 [af4e108].

**riscv-arch-test** [2780b68; `verif/arch-test/README.md`]: the official RV32E `E` suite
passes on the ISS and the RTL core, **39/39 tests, 156/156 checks**, against QEMU reference
signatures; a changed expected word and a mutated `sra` are both caught.

### 5.5 Coverage and mutation testing

Merged in 0804c98 and 06fb347 [`mutation/RESULTS.txt`]. Verilator coverage of the regression:
**line 99.7%, toggle 91.8%, expression 99.5%** (before the gap tests: 99.6%, 88.2%, 94.6%).
mcy made 199 mutants per module. A mutant is killed by RTL-vs-ISS lockstep or, if it survives,
by the full-chip suites; survivors of both go to a Yosys equivalence proof. The round-1
survivors showed where the tests were weak, and new test files were written for those gaps:
illegal encodings, thread restart, a pin-conflict matrix, and port times near the 2^31 wrap,
every WIDTH in both bit orders and CFG writes swept across a transfer's start cycle. They found
no RTL bug, and raised the kill rates. mt_core was mutated afresh after 6.8; that led to two more
tests (stores that must write nothing), again without an RTL bug:

| Module | Round 1 kill rate | Final kill rate | Excl. proved equivalent | Not proved |
|---|---|---|---|---|
| mt_alu | 93.5% | 95.0% | 99.5% | 1 |
| mt_decode | 87.9% | 95.5% | 97.9% | 4 |
| mt_pinmux | 88.9% | 93.5% | 97.9% | 4 |
| mt_core (final core, 6.8) | 84.4% | 93.0% | 96.9% | 6 |
| mt_port | 83.4% | 92.5% | 98.9% | 2 |

Each remaining survivor is judged in `mutation/RESULTS.txt` (illegal-only encodings, rare
pin-claim combinations, writes the software contract forbids). The port round also found a
specification gap: changing the bit order (`CFG[15]`) mid-transfer made RTL and
ISS disagree. The owner chose to make it undefined, like PERIOD and WIDTH changes [b78705f].

### 5.6 What the checks caught

Real bugs found. RTL or ISS: double-sent TX word
[bfd1dc6]; ISS `GPIO_IN` readback [7d79a63]; late `OUT_AT` at the wrap edge [c332cff]; the ISS
switched a port's in pin one cycle early after a CFG write [823e9c7]. The last one showed as false
START/STOP flags in 6 of 50 random port programs that only the coverage script ran. The RTL was
right, but the GPU model had the same mistake, so the two models agreed with each other and only
the comparison with the RTL could show it. Since the fix 2,050 of 2,050 such programs pass, and 50 of
them now run in every regression.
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
[c7e053b] and on the **post-layout netlist** of the CI-verified chip 1cd0faa, where buffers and
hold cells are identities by their Liberty functions [5a97e6b]. Plain name matching proved 877
of 928; the other 51 were closed cause by cause, **without excluding any partition**: register
copies made by synthesis are found and shown by a SAT proof to load exactly what their
originals load, and the SRAM enable partitions get the logic behind their pins. On the
**post-layout netlist of the final design** (6.8) all 1,034 partitions are proved.

**Gate-level simulation** (`scripts/gl-test.sh`): the full-chip cocotb suites on a netlist
with the PDK's cell and SRAM models, about 15 times slower than RTL. The register file has no
reset by design; RTL tests zero it from cocotb, so on gates the chip zeroes it itself (that
harness gap caused the only gate-level failures seen). **All 11 suites pass on the post-layout
netlist** of the final design, as they did on 1cd0faa [e5cdac9], and Tiny Tapeout's own gl_test passed in CI (section 6.1). Vivado's
netlist passes the ten suites run on it (section 7).

### 5.8 Transistor-level I2C pad check

Whether I2C works electrically depends on the pad and the pull-up, so `verif/analog/run.py`
simulates the PDK's own IO-cell netlists with its PSP103
transistor models in ngspice: 4, 16 and 30 mA pads x three corners x pull-ups 1k-10k x bus
capacitance 50-400 pF, 144 transients, each checked against the UM10204 electrical limits and
our presets' timing [228b909; `verif/analog/README.md`]. Every timing check holds up to
RC = 1.0 us at 100 kHz and 235 ns at 400 kHz, agreeing with the arithmetic in `i2c.c`.

The finding that matters is the low level. Tiny Tapeout's IHP top level instantiates the `uio`
pins with the **4 mA pad** [a24ef5d], and that pad does not meet I2C's VOL <= 0.4 V at a 3 mA
sink at any corner (0.94 V typical). Worst-case VOL is 1.08 V with 1k (never a valid low),
0.47 V with 2.2k and 0.22 V with 4.7k. Hence the recommendation in `docs/info.md`: **4.7 kOhm
pull-ups**, 100 kHz on a bus up to about 200 pF, 400 kHz only on a short bus (about 50 pF).
Limits: lumped capacitance, no Monte Carlo; the pad type comes from the earlier IHP shuttle's
top level.

## 6. Physical design

Die 1724.16 x 710.64 um (8x4 tiles); pins on the top edge. IMEM and DMEM are two IHP
`RM_IHPSG13_1P_1024x32` macros, about 23% of the die; their power hookup follows Tiny Tapeout's
`ttihp-cmos5l-sram-example` [07ae1dd]. This was the hardest part of the project. It is told in
order with the wrong turns, because the lessons are in them.

### 6.1 Result

The final chip adds three owner-approved changes to 1cd0faa, the last chip before the target
roles: the SPI/I2C target roles with registered pin selects [c4d0039], the in-flow IR-drop report
back on [89f8ffd], and the registered register-file write with its routing settings [687f04a, 6.8].
It passed **every official Tiny Tapeout CI check: gds (2 h 09 min), precheck, gl_test and viewer**
(commit 66e206d on `explore-routing`, same RTL and configuration as main; GitHub run 50986086388),
as 1cd0faa had (run 49620049692). The numbers are from our local build of the same files with the
tool versions CI uses:

| Check | Final design | 1cd0faa |
|---|---|---|
| Full LibreLane flow | routing 0 violations; antenna and LVS pass; all CI checks pass | same |
| Tiny Tapeout precheck incl. IHP's DRC deck | all 10 checks pass, in CI and locally | passes in CI |
| Setup slack, 60 MHz, slow / typ / fast | +0.73 / +6.88 / +10.11 ns | +0.18 / +6.45 / +9.78 ns |
| Hold | met at all corners (+0.04 ns) | met at all corners |
| Standard-cell utilization | 73.7% (79.8% with the SRAMs) | 72.8% (79.1% with the SRAMs) |
| In-flow IR-drop report (typ) | runs; worst 0.35 mV VPWR, 0.47 mV VGND | off |
| Gate-level simulation | 11/11 full-chip suites on the post-layout netlist; CI `gl_test` | 11/11 full-chip suites on the post-layout netlist [e5cdac9] |
| Equivalence (EQY) | 1,034/1,034 partitions, post-layout | 927/927 partitions, post-layout and synthesized [5a97e6b] |
| Static IR drop, 30 cases | not rerun | worst 2.77% of VDD; grid fully connected (6.7) [940e3dd] |

In short, the configuration is: SRAMs at the
right end of the die (x 868.84 and 1295.96 um, flipped), no Metal4 obstruction, global-routing
layer derate 0.20, wire RC calibrated to the routed parasitics, a 1.0 ns slew limit, repair after
global routing, a filler fix for LVS, the IR-drop report on with a GDS-checked SRAM LEF, and the
flip-flop register file (`src/config.json` comments).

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
TopMetal1 is Tiny Tapeout's power) [`scripts/pe/route-sweep-results.md`]. Binning the
violations that never cleared by position put **12,417 of 15,013 Metal4 shorts inside the two
SRAM footprints** [d9fb472]: the SRAMs block Metal1 and Metal3, so a net sent across them has no
horizontal layer and runs wrong-way on Metal4 into the macros' power stripes.

*The wrong fix: Metal1 as a second horizontal layer, plus a Metal4 obstruction over the SRAMs.*
The local estimator showed overflow 0 and detailed routing falling from 168,399 to 548
violations [d9fb472, 2876a18]. CI build #5 was worse than #4: CI's global router gave Metal1 only
17,697 routing resources against Metal3's 199,636, and detailed routing sat near 14,450
violations, now on the obstruction (`docs/STATUS.md`, session 14). The estimator ran a 2022
OpenROAD, while LibreLane 3.1.0rc1 pins OpenROAD 26.4, and the old version mis-modelled Metal1
capacity. **A local estimate is valid only for the tool version and settings it was calibrated
on.** OpenROAD 26.4 is now installed locally, so local builds run the CI flow.

*Many variants at once.* With the owner's standing permission for one branch,
`explore-routing` [57bef24], a workflow builds a matrix of configurations in parallel, each a
full flow on its own GitHub runner. Round 3 found the cause (session 15): with logic to the
right of DMEM, global routing sent nets across the macro; with **both SRAMs at the right end**,
the variants reached 0 violations. The obstruction only added shorts and was removed; a layer
derate of 0.20 was fastest.

### 6.4 LVS: decap fillers on signal wires

Every build that finished routing then failed LVS, with real shorts [e8020fc, merged 5efcc56]:
fill insertion runs after detailed routing and puts decap cells, whose Metal1 supply fingers
cover most of the cell height, into empty sites, and with Metal1 now routed many of them had
signal wires over them. A new plug-in step, `Project.ClearFillers` (`odb_fill_clear.py`),
replaces each filler that clashes with signal Metal1 by the widest clear decap or a plain
filler: 4,497 of 16,608 decaps were swapped, and Netgen reported "Circuits match uniquely".

### 6.5 Timing: -8 ns the flow did not see

With LVS clean, the slow corner missed setup by **8.09 ns** at 3,514 endpoints [e8020fc],
although the resizer had reported +0.055 ns after clock-tree synthesis. The cause was the
parasitic estimate [fa41e4f]: before routing, wire load came from the tech LEF, 0.07-0.09 fF/um,
against 0.19 fF/um in the routed SPEF, so repair sized long nets for half their load. The fix is
configuration only: `LAYERS_RC` calibrated to the SPEF, a 1.0 ns slew limit, and repair after
global routing. On a GitHub runner the full flow then passed with setup +0.22 ns and hold met
(round 7, variant F_all), and that variant became main. A cycle-exact restructuring of the worst
path, a registered one-hot input-pin select, was verified in parallel as a reserve [86f0ddc].
The target roles needed it: their clock-pin select missed the slow corner by 0.87 ns (hold
-0.14 ns); with both selects registered [009fe08] the merged chip had +0.22 ns in a local build.

### 6.6 The latch register file, and what was not done

Before the floorplan change, a local build failed detailed placement: about 3,600 hold cells
went into regions packed to 85.6% (session 13). The owner's idea, a latch register file (Ibex
style, one clock gate per word), cut synthesized area 20% [ee3c1d2] and made placement converge,
but made the slow corner worse, and its clock-gate cell is on the PDK's exclude list. With the
final floorplan and RC the flop design met everything, so the latch version stays **merged but
off** (`MT_RF_LATCH`). FIFO depth 2 and three ports were measured but not applied: by the
owner's rule [2344213] a failing physical fix first gets a study of everything that keeps the
feature set, and only the owner decides a cut. **No feature was cut.**

### 6.7 Power grid and IR drop

The 2P_64x32 macros first planned for the register file failed CI's power-grid check
[31faf81]. The 1P macros pass, but the in-flow IR-drop report stopped with PSM-0069: our VPWR
stripes cross a Metal4 obstruction band in the SRAM LEF, and KLayout finds **0 um^2 of Metal4
in the SRAM GDS** inside all 32 band rectangles [940e3dd; `verif/irdrop/README.md`]. LVS matches
every power pin, so for the first CI-verified chip the owner turned the report off with that
reason recorded [1cd0faa], and IR drop was analysed separately.

`verif/irdrop/run.sh` builds an OpenROAD database from the final DEF with a patched SRAM LEF
(the PDK LEF minus exactly those 32 rectangles), reads the routed SPEF and runs PSM for 3
corners x 2 activities x 5 supply-entry models [940e3dd]. All 30 cases report both nets fully
connected. The worst total (VPWR drop plus VGND bounce) is **2.77% of VDD**, at the fast corner
with every net toggling in 20% of cycles, both SRAMs at their highest access energy every cycle
and power entering from one tile edge only; the typical case is 0.55%. A common static sign-off
rule is 5%. Not modelled: Tiny Tapeout's power switch.

The patched LEF (`verif/irdrop/*.noband.lef`) also lets the in-flow report run; precheck still
uses the real SRAM GDS. Built with it on `explore-routing` [0f64e24], the chip passed gds,
precheck, gl_test and viewer in CI (run 49722746268), and the owner adopted it on main [89f8ffd].
On the final main the in-flow report gives a worst drop of 0.45 mV on VPWR and on VGND at the
typical corner (6.1).

### 6.8 The six-hour limit: fix the path, not the symptom

With the target roles in, the design routed cleanly on our machine but not inside GitHub's 6-hour
job limit, and each attempt to fix hold time made one of the two worse. A larger hold margin on
the whole chip (0.1 ns) added so many delay cells that detailed routing ran out of time; a smaller
one (0.08 ns), or a split of 0.05 ns at placement and 0.1 ns after global routing, missed timing.
Asking for the extra margin only at the SRAM clock pins (`src/pnr.sdc`) met timing locally, but
with +0.074 ns of setup slack, and its CI run was cancelled at 6 hours.

Two measurements changed the approach. **1,457 of the 2,401 delay cells hung on register-file
flip-flops**, and the slowest path in every build was the same one: an MMIO load whose result went
through a chain of buffers to all 64 registers, about 3 ns of a 16.7 ns clock. Both came from one
place, the register file's write port, so more margin could only add cells around it. The fixes:

- **Register the write port** (`src/mt_core.v`) [687f04a]. The write data stops at 32 flip-flops
  and reaches the 64 registers in the next clock. Instructions still retire in the same cycles.
- **Move wires off Metal2** (`GRT_LAYER_ADJUSTMENTS`). Two thirds of the first-pass violations were
  on Metal2, while Metal4, which runs the same way, was 23% used.
- **Let the last repair step aim higher** (`GRT_RESIZER_SETUP_SLACK_MARGIN` 0.3 instead of 0.025):
  0.18 ns gained in a one-step test, for 43 more resized cells.

| Local build, same tools and machine | Before (73affe8) | After |
|---|---|---|
| Setup slack, slow corner | +0.074 ns | **+0.725 ns** |
| Hold slack, fast corner | +0.032 ns | +0.039 ns |
| Delay cells before routing | 2,401 | 1,113 |
| Violations after the first routing pass | 48,216 | 28,018 |
| Detailed routing, CPU time | 19.2 h | **8.6 h** |
| Routed wire | 2.45 m | 2.22 m |

Routing, antenna and LVS are clean, all regression suites pass, the thread-isolation proof covers
the new stage, and EQY proves the final netlist equal to the RTL. The official CI run finished in
2 h 09 min and passed every check (6.1). The lesson: when a tool keeps adding cells in one place, look at the circuit
there before tuning the tool.

## 7. FPGA flow and demo-board loader

`fpga/` wraps the unchanged chip RTL for the Real Digital Boolean Board (Spartan-7 XC7S50):
block RAM behaving like the IHP SRAM wrapper, an MMCM making 60 MHz (50 MHz option), and a
UART-to-SPI bridge so `tools/mtload` loads programs over USB [7141c5e, 33d3207].

**Timing.** With Vivado's default flow the longest path (41 logic levels, 21.3 ns) missed
60 MHz by 4.8 ns. `fpga/build.tcl` closes it without touching the chip, with retiming and
aggressive directives [afeee51]; the 60 MHz margin is small (setup +0.061 ns) and
placement-dependent, so the script tries up to five placement strategies; 50 MHz has +1.519 ns
[394fbd5; `fpga/README.md`]. Both bitstreams are built (5,986 LUTs, 18.4%). Because retiming
moves flip-flops, the chip suites also run on Vivado's 60 MHz netlist: all ten pass.

**Pins.** Our first pin file, written from memory, was wrong (11 pins were display pins, 5 did
not exist) [33d3207]. Every pin is now checked against Real Digital's constraints file,
schematic and manual, recorded by SHA-256 [10bd4d1]. The default map uses Pmods A and C, where
the documents agree; for Pmod B they disagree on four pins, so a 36-LUT pin-finder bitstream
settles it on the board first [aca2ac7]. The first Pmod carries all the pins eight demos use,
so one 8-channel analyzer connector covers them [`fpga/README.md`]. Not yet tried on the board.

**Demo-board loader** [9d368fa]: MicroPython firmware for the demo board's RP2350 bridges
USB serial to SPI; 14 tests run it under CPython against a fake board and a debug-port
model. Not yet tried on a real board (`tools/mtload/README.md`).

## 8. Limitations and future work

**Port limitations found by writing drivers** (the test of "no protocol-specific hardware"):

1. **No timed direction switch for a bidirectional pin.** SWD stops SWCLK and rewrites CFG at
   each turnaround [fd7fa81].
2. **The CRC unit sees every sub-bit**, so with multi-sub-bit encodings (WS2812, 1-Wire) it
   cannot run on the bus port; 1-Wire uses a spare port or C [57f8587].
3. **No TX underrun flag**; WS2812 infers underrun from "busy" at the frame's end [57f8587].
4. **Every sample is pushed**: a 1-Wire slot puts 14 samples into the 4-deep RX FIFO.
5. **An external clock came late.** The PS/2 driver predates `CFG[21]` and is bit by bit in C
   (fine at <= 16.7 kHz); target roles reach about 5 MHz SCK because of the input synchronizer
   (4.5), and a target clocks only while a word is queued, so it must queue as many words as it
   expects to receive.
6. **No carrier gating**: NEC bursts are whole carrier periods (552.3 us for 562.5 us). One
   pending `OUT_AT` per port; an armed `START_AT` holds back already-queued words.
7. The clock stops between words when the width changes; the I2C *controller* driver detects a
   target's clock stretching but does not follow it; PERIOD, WIDTH and bit order must not change
   during a transfer.

**Other limits.** IMEM is 4 KB; the USB keyboard takes 4076 B and all four ports, so nothing else runs
beside it. Line coding (NRZI, bit stuffing, Manchester) and clock recovery are done in C, which sets the
limits in 4.6: CAN to 500 kbit/s, Ethernet reception only with little jitter, one frame at a time. Full-speed
USB and 100 Mbit Ethernet are out of reach. Nothing is verified on hardware.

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
configuration and its push to main, turning the in-flow IR-drop report off [1cd0faa] and later
back on [89f8ffd]; merging the target roles once they met timing [c4d0039];
the bit-order rule [b78705f]; every download,
with failed ones reported rather than worked around [528ca91]; installing Vivado [3ce9470];
explicit permission for every GitHub action, with one standing exception for the
`explore-routing` branch [57bef24]; commits under the owner's authorship only (this section is
the disclosure instead); and the checks only a human can do on hardware.

**Where the AI got things wrong, and what caught it:**

- **Trusting estimates outside their calibration.** The local estimators ran a 2022 OpenROAD
  and were trusted for a new kind of fix (Metal1 routing) that it mis-modelled; CI build #5
  showed it (6.3). The area estimate was taken as a proxy for "will route" (build #4 showed it
  is not), and the flow's own pre-route timing hid an 8 ns miss (6.5). Lesson: before trusting
  an estimate, check what it was calibrated on.
- **Calling something impossible without trying it.** Claude told the owner that USB and Ethernet
  needed hardware the chip lacks. The owner asked again; a short test showed that Ethernet
  transmission already worked, and all three missing protocols followed (4.6).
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
`test_dmx512`, `test_targets`). FPGA: `fpga/README.md`. Loader: `tools/mtload/README.md`.

## Appendix: open items

- Optional: the 30-case IR-drop analysis on the final netlist (6.1 lists it for 1cd0faa).
- Analog: confirm the `uio` pad type on the shuttle actually used; the 100-220 Ohm series
  resistor for the 400 kHz minimum fall time is not simulated.
- FPGA: pin finder on the board (Pmod B), hardware demo. Demo board: VERIFY list on hardware.
- Review of section 9 by the team.
