# Plan 2 — Timed ports, pin mux and the must-ship protocols

**Goal:** turn the Plan 1 core into a protocol emulator: four timed ports that put bits on
pins on exact clock cycles, a pin mux with open-drain, a CRC unit, and C drivers plus
independently checked demos for **UART, SPI (modes 0–3) and I2C** in controller role, all
four ports usable at once from four threads.

**Spec:** design doc §5.3, §5.4, §6, §9. **Builds on:** Plan 1 (everything there stays green).

**Status:** approved by the owner (2026-12-10, session 3). Execution: native, sized by `scripts/jobs.sh`.

## Global constraints (in addition to Plan 1's)
- Every behaviour is defined first in the Python ISS (`model/metronome/iss.py`), then built in
  RTL and compared **cycle by cycle on the pins**, not only on retired instructions.
- No protocol-specific hardware (design doc anti-goal): ports only shift, time, code and CRC.
- Owner rules in `CLAUDE.md` apply: C only for user programs, no system installs, every GitHub
  action only with the owner's explicit permission, no AI contributor attribution.
- Parallel runs are sized by `scripts/jobs.sh`; GPU only where it cuts CPU load.

## Pinned decisions (all tasks rely on these)

**MMIO:** port k (0–3) at `0x2000_1000 + 0x100*k`. Word registers:

| Offset | Name | Access | Meaning |
|---|---|---|---|
| 0x00 | CFG | RW | [4:0] out pin, [9:5] in pin, [14:10] clock-out pin (pin 31 = none); [15] LSB first; [16] idle level of out pin; [17] clock out enable; [18] CPOL; [19] CPHA; [20] open-drain out; [21] EXTCLK external clock, [22] FRAME START/STOP detection (Plan 3 Task 3, see below); [30] SNIFF edge capture (Plan 3 Task 2, see below); [31] port enable . Do not change [15] (bit order) during a transfer: undefined (found by mutation testing; owner 2026-12-14) |
| 0x04 | PERIOD | RW | bit period P in cycles, 2..65535. Must not change during a transfer or while a WAIT with a timeout or with start on event is armed and has not fired (undefined; found by the GPU cross-check and formal) |
| 0x08 | WIDTH | RW | bits per word, 1..32 |
| 0x0C | TX | W, blocking | push a word; blocks (replay) while the TX FIFO (depth 4) is full |
| 0x10 | RX | R, blocking | pop a word; blocks while the RX FIFO (depth 4) is empty |
| 0x14 | STATUS | R / W1C | [2:0] TX level, [5:3] RX level, [6] busy, [7] LATE (sticky, write 1 to clear), [8] last WAIT timed out, [9] RX overflow (W1C), [10] a WAIT is armed and has not fired (read only; Plan 3), [11] START, [12] STOP: FRAME events (sticky, W1C; Plan 3 Task 3) |
| 0x18 | START_AT | W | first bit of the next transfer starts at absolute time T |
| 0x1C | OUT_VAL | RW | value that OUT_AT drives |
| 0x20 | OUT_AT | W, blocking | captures OUT_VAL now; from cycle T the out pin rests at that level; blocks while one is pending |
| 0x24 | WAIT | W | arms a watcher (checks every cycle from the next one): [1:0] 0 low, 1 high, 2 rising, 3 falling; [2] start on event (Plan 3): when the condition is met at cycle E, START_AT is armed for E + PERIOD in that cycle (as if written then); from the WAIT write until then no transfer starts (words can be queued in advance); a timeout keeps that hold, a START_AT write or a WAIT with [2] = 0 ends it; [31:16] optional timeout in periods (0 = none). Reading EVENT_TIME blocks until it fires |
| 0x28 | EVENT_TIME | R | cycle at which the last WAIT condition (or timeout) happened; STATUS[8] says which |
| 0x40 | CRC_POLY | RW | polynomial (normal form) |
| 0x44 | CRC_VALUE | RW | running CRC; write = init |
| 0x48 | CRC_CFG | RW | [4:0] width−1, [5] reflected (LSB-first LFSR, for CRC5/16-USB, CRC32), [8:7] feed: 0 off, 1 TX bits, 2 RX bits. Final XOR is done in C |

**Edge capture (Plan 3 Task 2, CFG[30] SNIFF):** while SNIFF is set (CFG value after this
cycle's write), every cycle n whose in-pin level differs from cycle n-1's pushes
`(level << 31) | (n & 0x7FFF_FFFF)` into the RX FIFO (level = new level); a full FIFO drops
the word and sets STATUS[9] RX_OVERFLOW (W1C). The shifter's own RX words are not pushed
while sniffing; TX/OUT_AT/WAIT/CRC unchanged. SNIFF works without ENABLE (capture-only port
claims no pins). Do not change the in pin in a CFG write whose result has SNIFF set (select
the pin first). Pins 0..6 are captured at the pin-mux output: pad edge = word time + 1.
Hardware: a 2:1 mux on the RX FIFO write data/strobe, no new registers.

**External clock (Plan 3 Task 3, CFG[21] EXTCLK, CFG[22] FRAME):** the port shifts on edges of
the pin in CFG[14:10] (an input here, same 20-pin selection as the in pin) instead of its
PERIOD timer, so the chip can be an SPI or I2C target. Edges and mode bits are taken with CFG
as it was at the start of the cycle. A "sample" edge goes to level !(CPOL ^ CPHA) and reads the
in pin (bit i; the last bit pushes the RX word in that cycle); a "drive" edge after the bit
was sampled shows bit i+1 from the next cycle, or after the last bit ends the word (the next
queued word starts back to back); a drive edge before the sample does nothing. Bit 0 shows
from the first cycle of the transfer; words start as in timed mode. FRAME: an in-pin change
with the clock high in this and the previous cycle sets STATUS[11] (fall, START) or [12]
(rise, STOP) and aborts the running word. Clock stretching: after a drive edge that leaves the
port without a transfer, the clock-out level (= !stretch with EXTCLK; on the pin only with
CLK_OUT, meant open-drain) holds the clock low until a transfer has run PERIOD/2 cycles
(data set-up before the clock may rise). Pad timing: input edge -> data pad change in
(3, 4] cycles; each clock level >= 2 cycles; a controller reading us half a period after its
drive edge needs a half period >= 4 cycles + its set-up (6 recommended: 5 MHz SCK). Do not
change EXTCLK, FRAME, CPOL, CPHA, LSB first, the clock pin, PERIOD or WIDTH during a word.
Hardware: 5 flops (prev_ck, sampled, stretch, two flags) + 2 CFG bits per port, a 20:1 clock
pin select; shifter, counters, FIFOs, CRC shared.

**Time rule:** a command for time T acts on the first cycle c with `(int32)(c − T) >= 0`. If T
is already past when the store commits, it acts on the next cycle and sets **LATE**. (Plan 3:
this holds for every reached T, including T = commit − (2³¹ − 1), where the next cycle already
reads as 2³¹ before T; OUT_AT used to stay pending for 2³¹ cycles there.)

**GPIO aliases (Plan 3):** `0x2000_0110` GPIO_OUT_SET, `0x2000_0114` GPIO_OUT_CLR,
`0x2000_0118` GPIO_OE_SET, `0x2000_011C` GPIO_OE_CLR: write-only (read 0); bits written as 1
are set / cleared, the others keep their value (a sub-word store only touches its bytes);
applied at the end of the cycle like every write. Threads can share GPIO without
read-modify-write races.

**Bit timing** (transfer starting at t0): bit i is driven on the out pin from cycle
`t0 + i*P`; the in pin is sampled at `t0 + i*P + P/2` (integer division); with clock out
enabled, the clock pin toggles at `t0 + i*P` (leading) and `t0 + i*P + P/2` (trailing), with
CPOL/CPHA choosing which edge carries data (SPI modes 0–3). The next queued word starts
immediately after the last bit, with no gap (so back-to-back UART bytes need no CPU help).
A thread that is late to refill the FIFO leaves the line at the idle level.

**Pin mux:** each output-capable pin (GPIO bits 0–14) is driven by the GPIO register unless a
port's CFG claims it (out or clock-out). Two ports claiming one pin: the lower port number
wins (a formal property checks a pin never has two drivers). Open-drain pins only ever drive
0 or release (`uio_oe` = 0); they never drive 1 (formal property). Ports read any of the 20
synchronized pins.

**Resources (targets, revisit after area):** 4 ports; TX/RX FIFOs 4 × 32 bits each; one CRC
unit per port.

## Tasks

### Task 1: Tools for independent protocol checking
- `scripts/setup-tools.sh`: add sigrok-cli (AppImage) and a VCD → sigrok path; add the local
  hardening tools set up in Plan 1 (eda, magic, netgen, klayout, tt-venv) so a fresh machine
  gets them too.
- Test: decode a hand-written UART/SPI/I2C VCD with sigrok and get the known bytes.

### Task 2: ISS port model and C API
- `model/metronome/ports.py` (used by `iss.py`): CFG, FIFOs, bit timing, OUT_AT, WAIT,
  START_AT, LATE, CRC, pin mux, open-drain; per-cycle pin values exposed for comparison.
- `sw/include/metronome.h`: `mt_port_config()`, `mt_port_put()`, `mt_port_get()`,
  `mt_port_out_at()`, `mt_port_wait()`, `mt_port_start_at()`, `mt_crc_*()`.
- Tests: unit tests per register and per timing rule (exact cycle of every edge), wrap-around,
  LATE, FIFO full/empty replay, two threads on two ports.

### Task 3: Port RTL
- `src/mt_port.v` (one unit), `src/mt_ports.v` (4 units + MMIO decode), `src/mt_pinmux.v`.
- Lockstep extended: `test/lockstep.py` also compares every pin, every cycle, with the ISS.
- Random tests: `rgen.py` grows port operations (config, put/get, out_at, wait, start_at)
  so the random lockstep covers ports; the GPU coverage run picks seeds again.

### Task 4: UART (TX and RX)
- `sw/lib/uart.c` + `sw/examples/uart_echo.c`, `uart_hello.c`.
- Tests: sigrok UART decoder on the RTL waveform; a cocotb UART model at the far end (echo
  loopback); random baud rates and data; framing at the extremes (P = 2, P = 65535).

### Task 5: SPI controller, modes 0–3
- `sw/lib/spi.c` + example talking to a SPI flash model (read ID, read/write a page).
- Tests: sigrok SPI decoder for every mode; cocotb SPI flash model; back-to-back transfers.

### Task 6: I2C controller (open-drain)
- `sw/lib/i2c.c` + example reading/writing an EEPROM model; ACK/NACK handling; repeated
  start; 100 kHz and 400 kHz timing.
- Tests: sigrok I2C decoder; cocotb I2C EEPROM model with pull-ups modelled; open-drain
  checked on the pads.

### Task 7: CRC unit
- Feeds from shifted TX or RX bits. Tests against a Python reference for CRC5-USB, CRC8,
  CRC15-CAN, CRC16-USB/CCITT, CRC32 (reflect variants); formal equivalence of the parallel
  CRC update against a 1-bit-per-cycle LFSR.

### Task 8: Four protocols at once
- `sw/examples/all_four.c`: UART, SPI, I2C and a blink on four threads and four ports.
- Test: all decoders agree, and each port's timing is identical to running it alone.

### Task 9: Formal properties for ports and pin mux
- OUT_AT changes the pin on exactly the commanded cycle (or the next, with LATE); FIFO
  invariants (no loss, no duplicate, order); WAIT returns the true event time; a pin never has
  two drivers; open-drain never drives 1. BMC + unbounded (PDR) as in Plan 1.

### Task 10: Coverage and mutation testing
- Verilator line/toggle coverage of the whole regression; cocotb functional coverage
  (port options × protocols × thread interleavings).
- mcy (mutation) on `mt_port`, `mt_pinmux`, `mt_core`: report the kill rate in the write-up.

### Task 11: Area, timing and the chip build
- Re-run `scripts/synth-area.sh` and `scripts/sta-resized.sh`; floorplan update in
  `src/config.json` if logic grew; GitHub gds/precheck/gl_test (each GitHub action only with
  the owner's permission); fix what the flow reports.

## After Plan 2 (stretch, Plan 3 candidates)
Target roles (external clock), line coders (NRZI, bit stuffing, Manchester) and the DPLL for
USB LS and 10BASE-T, edge-capture sniffer mode, extra protocol examples (WS2812, 1-Wire,
PS/2, SWD, JTAG, CAN), FPGA wrapper on the Boolean Board, write-up and demo video.

## Review focus
1. Bit-timing rule at P odd/even and at P = 2 (sampling point, clock edges).
2. Back-to-back words with no gap, and the idle level when the FIFO runs dry.
3. LATE semantics at the counter wrap.
4. Two ports claiming one pin; open-drain on `uio` vs output-only `uo_out` pins.
5. A blocking port access while the debug port halts the thread (like `WAIT_UNTIL` in Plan 1).
