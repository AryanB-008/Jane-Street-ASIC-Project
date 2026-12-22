## How it works

Metronome is a protocol emulator you program in C. It has no UART, SPI, I2C or other
protocol block. Instead it has a small 4-thread RISC-V processor and four generic **timed ports**, and
every protocol is a C library that uses them. Any port can also record every edge on any pin
with a timestamp, so the chip can debug its own bus.

**The processor.** RV32E (16 registers), one instruction per clock. Four hardware threads
take turns in a fixed order, so each thread runs every 4th clock (15 MIPS per thread at
60 MHz) and never slows the others down. There are no interrupts: a thread that waits for
something simply stops issuing until it can go on. Programs are written in C, compiled with a
stock RISC-V GCC (`-march=rv32e_zicsr -mabi=ilp32e`) and loaded over SPI. Memories: 4 KB
instruction SRAM and 4 KB data SRAM (IHP `RM_IHPSG13_1P_1024x32` macros).

**Hardware owns timing, C owns logic.** C cannot promise exact cycle counts, because the
compiler chooses the instructions. So C tells the hardware *what* should happen on a pin and
*when* (an absolute cycle number, or a bit period), and the timed port makes it happen on
exactly that cycle, however fast the C code ran, as long as the code was early. If it was
late, the action happens on the next cycle and a sticky `LATE` flag is set, so missed
deadlines are visible.

**Timed ports.** Each of the four ports has a 32-bit shifter (1 to 32 bits per word, LSB or
MSB first), a bit period of 2 to 65535 clocks, 4-word TX and RX FIFOs, an optional clock
output with CPOL/CPHA (SPI modes 0-3), "start the next transfer at cycle T" (`START_AT`),
"set the pin level at cycle T" (`OUT_AT`), a pin watcher that records the exact cycle of an
edge or level with an optional timeout (`WAIT` / `EVENT_TIME`), open-drain output, and a
programmable CRC unit (width 1 to 32, normal or reflected) fed by the bits the port shifts
out or in. Queued words leave back to back with no gap. In **edge-capture (sniffer) mode**
the port pushes `{level, NOW[30:0]}` into its RX FIFO on every change of its input pin,
without claiming any pin. In **external-clock mode** the port shifts on another device's clock
edges instead of its own timer, so the chip can also be an SPI target or an I2C target (with
START/STOP detection and clock stretching).

**Timing rules.** A command for time T acts on the first cycle c with `(int32)(c - T) >= 0`.
A transfer starting at cycle t0 drives bit i from `t0 + i*P` and samples the input pin at
`t0 + i*P + P/2`. Pads are registered: every pin changes one clock after its internal time.

**Physical design.** 60 MHz on IHP SG13CMOS5L, 8x4 tiles, two 4 KB SRAM macros. The final
layout (with the target roles) passes every Tiny Tapeout CI check, routes with 0 violations,
passes LVS and antenna checks, and meets setup (+0.73 ns slow corner) and hold at every corner. The flow's IR-drop report runs with a SRAM LEF checked against the SRAM GDS
(`verif/irdrop/`): worst drop 0.35 mV on VPWR and 0.47 mV on VGND at the typical corner; a separate
30-case analysis of an earlier CI-verified layout gave at most 2.77% of VDD. Details:
`docs/writeup/WRITEUP.md` section 6.

### Timed-port registers

Port k (0..3) is at `0x2000_1000 + 0x100*k` in the processor's address space.

| Offset | Name | Access | Meaning |
|---|---|---|---|
| 0x00 | CFG | RW | [4:0] out pin, [9:5] in pin, [14:10] clock pin: clock output, or the clock input with EXTCLK (31 = none); [15] LSB first; [16] idle level; [17] clock out enable; [18] CPOL; [19] CPHA; [20] open-drain; [21] EXTCLK: shift on the clock pin's edges, not the PERIOD timer; [22] FRAME: detect START/STOP (with EXTCLK); [30] SNIFF edge capture; [31] enable |
| 0x04 | PERIOD | RW | bit period P in clocks, 2..65535 |
| 0x08 | WIDTH | RW | bits per word, 1..32 |
| 0x0C | TX | W, blocking | push a word (waits while the 4-word FIFO is full) |
| 0x10 | RX | R, blocking | pop a word (waits while the 4-word FIFO is empty) |
| 0x14 | STATUS | R / W1C | [2:0] TX level, [5:3] RX level, [6] busy, [7] LATE, [8] last WAIT timed out, [9] RX overflow, [10] WAIT armed and not fired (read only), [11] START seen (in pin fell while the clock pin was high), [12] STOP seen (in pin rose while the clock pin was high); FRAME only, sticky, write 1 to clear |
| 0x18 | START_AT | W | the next transfer's first bit starts at cycle T |
| 0x1C | OUT_VAL | RW | level that OUT_AT will drive |
| 0x20 | OUT_AT | W, blocking | from cycle T the out pin rests at OUT_VAL (waits while one is pending) |
| 0x24 | WAIT | W | arm the watcher: [1:0] 0 low, 1 high, 2 rising, 3 falling; [2] start on event (at event cycle E, arm START_AT = E + PERIOD; no transfer starts before); [31:16] timeout in periods (0 = none) |
| 0x28 | EVENT_TIME | R, blocking | cycle of the last WAIT event or timeout (waits until it fires) |
| 0x40 | CRC_POLY | RW | polynomial (reflected mode: already bit-reversed; the C API does this) |
| 0x44 | CRC_VALUE | RW | running CRC; a write sets the initial value |
| 0x48 | CRC_CFG | RW | [4:0] width-1, [5] reflected, [8:7] feed: 0 off, 1 TX bits, 2 RX bits |

Software rules: do not change PERIOD, WIDTH or the bit order (CFG[15] LSB first) during a transfer, and do not change PERIOD
while a WAIT with a timeout or with start on event is armed. With EXTCLK, also do not change
EXTCLK, FRAME, CPOL, CPHA or the clock pin during a transfer.

Start on event (WAIT[2]): a receiver queues the word that clocks the reception in advance and
arms `WAIT` with bit 2; the port starts the transfer P cycles after the edge, so each bit is
sampled at its middle with no software in between. A timeout keeps transfers held; a
START_AT write or a WAIT without bit 2 releases them. The UART driver uses it: back-to-back
8N1 receive and echo in one thread works down to P = 22 clocks.

Edge capture (CFG[30] SNIFF): while set, each cycle whose input level differs from the
previous cycle's pushes `(level << 31) | NOW[30:0]` into the RX FIFO; if the FIFO is full the
word is dropped and STATUS[9] RX overflow is set. The port's own received words are not
pushed while sniffing. SNIFF works with enable = 0 (the port claims no pins). Do not change
the in pin in the same CFG write that sets SNIFF. Pins 0..6 are captured at the pin-mux
output, so the pad edge is one cycle after the captured time.

External clock (CFG[21] EXTCLK, for SPI/I2C target roles): the port shifts on edges of the
pin in CFG[14:10] (any of the 20 pins, as an input) instead of its PERIOD timer. CPOL/CPHA choose the edges as in SPI: an edge to
level !(CPOL^CPHA) samples the in pin, the opposite edge shows the next bit (only after the
current bit was sampled). Bit 0 shows as soon as a word is loaded; a word is clocked only
while one is queued. CFG[22] FRAME: an in-pin change while the clock pin is high (I2C START /
STOP) sets STATUS[11] / [12] and aborts the running word. Selecting another in pin or clock
pin with FRAME set can itself set one of these flags: clear them after such a CFG write. With clock out enabled (open-drain)
the port stretches the clock: it holds it low after a drive edge that leaves it without a
word, and lets go PERIOD/2 + 1 cycles after the next word's first bit shows. Timing: from the
clock's pad edge to our data pad change is more than 3 and at most 4 clocks; each clock level
must last 2 clocks or more; data on the in pin must be stable from 2 clocks before to 2 clocks
after a sample edge; an SPI controller that samples half a period after its drive edge needs a
half period of 6 clocks or more (SCK up to 5 MHz at 60 MHz). PERIOD only sets the stretch
release delay. Words are clocked only while one is queued: a target that expects N words
queues N words to send (0xFF when it has nothing to say); with stretching on, the clock is held
instead of losing edges. Demos: `sw/examples/spi_target.c`, `sw/examples/i2c_target.c` (pins
below).

Other registers: `THREAD_ENABLE` 0x2000_0000 (write 1 to start a thread), `START_PC[h]`
0x2000_0010+4h, `GPIO_OUT` 0x2000_0100 (20 bits), `GPIO_OE` 0x2000_0104 (8 bits, uio),
`GPIO_IN` 0x2000_0108, write-1-to-set/clear aliases `GPIO_OUT_SET` 0x2000_0110,
`GPIO_OUT_CLR` 0x2000_0114, `GPIO_OE_SET` 0x2000_0118, `GPIO_OE_CLR` 0x2000_011C (several
threads can share GPIO without read-modify-write), `NOW` 0x2000_0200 (cycle counter), `WAIT_UNTIL` 0x2000_0204 (a store
blocks the thread until that cycle).

### Pin map

| Pins | Use |
|---|---|
| `ui_in[0]`, `ui_in[1]`, `ui_in[2]` | SPI load/debug port: SCK, CS_n, MOSI |
| `uo_out[7]` | SPI load/debug port: MISO |
| `uo_out[6:0]` | GPIO pins 0..6 (outputs) |
| `uio[7:0]` | GPIO pins 7..14 (bidirectional; open-drain capable) |
| `ui_in[7:3]` | GPIO pins 15..19 (inputs) |

Any port can use any of the 20 pins as its input and any of pins 0..14 as its output or
clock output. A pin claimed by a port is driven by that port; otherwise it follows
`GPIO_OUT`/`GPIO_OE`. If two ports claim one pin, the lower-numbered port wins. An
open-drain pin only ever drives 0 or releases (`uio_oe` = 0); it never drives 1.

### C API (`sw/include/metronome.h`)

```c
mt_port_cfg_t c = { .out_pin = MT_PIN_UO(0), .in_pin = MT_PIN_NONE, .clk_pin = MT_PIN_NONE,
                    .period = 521, .width = 10, .lsb_first = 1, .idle_level = 1 };
mt_port_config(0, &c);                 /* UART TX, 115200 baud at 60 MHz */
mt_port_put(0, 0x200u | ('A' << 1));   /* start bit, 8 data bits, stop bit */
```

`mt_port_config`, `mt_port_put`, `mt_port_get`, `mt_port_start_at`, `mt_port_out_at`,
`mt_port_wait` (returns the exact event cycle), `mt_port_status`, `mt_port_late`,
`mt_crc_config`, `mt_crc_value`, `mt_now`, `mt_wait_until`, `mt_thread_start`,
`mt_gpio_*`, and for edge capture `mt_port_sniff_start/stop/read`, `mt_port_rx_count`,
`mt_sniff_level`, `mt_sniff_time`, `mt_port_overflowed`. Protocol drivers built on it:

- `sw/lib/uart.c`: 5-9 data bits, parity, 1-2 stop bits, TX and RX;
- `sw/lib/spi.c`: controller, modes 0-3, chip select by GPIO or by a port at an exact cycle;
- `sw/lib/i2c.c`: controller, open-drain, repeated START, ACK polling. Presets: standard mode
  93.75 kHz and fast mode 366 kHz at 60 MHz, slightly below 100/400 kHz so that every UM10204
  timing holds with a realistic pull-up rise (bus RC up to 1 us and 300 ns);
- `sw/lib/jtag.c`: JTAG host on two ports (TCK/TDI/TDO and TMS), TAP state tracked in C,
  shortest-path `jtag_goto()`, IR/DR scans of any length; TCK at most clk/8;
- `sw/lib/swd.c`: SWD host on one port (SWCLK, SWDIO with a pull-up), parity, ACK
  OK/WAIT/FAULT with WAIT retry, line reset, JTAG-to-SWD switch (tested at SWCLK = clk/8
  to clk/33);
- `sw/lib/ws2812.c`: WS2812 LED chain, 3 sub-bits of 25 cycles per LED bit (1.25 us at
  60 MHz), frames back to back, 80 us reset;
- `sw/lib/onewire.c`: 1-Wire master, standard speed, reset/presence, ROM commands, Dallas
  CRC8 (software or a spare port's CRC unit), DS18B20 helpers;
- `sw/lib/ps2.c`: PS/2 keyboard host, both directions, parity check and resend, 10 to
  16.7 kHz;
- `sw/lib/nec_ir.c`: NEC infrared send (38 kHz carrier from a port) and receive (from
  edge-capture time stamps), repeat codes, extended addresses;
- `sw/lib/dmx.c`: DMX512 transmitter, E1.11 BREAK/MAB, short packets padded to the minimum
  packet time;
- `sw/lib/usb_ls.c`: USB low-speed device (1.5 Mbit/s, 40 clocks per bit): control endpoint and one
  interrupt IN endpoint, enumeration, standard and HID requests, answers within 7.3 bit times
  (limit for a device with a fixed cable: 7.5). Uses all four ports and two threads;
- `sw/lib/can.c`: CAN 2.0A/B node, 11-bit and 29-bit identifiers, data and remote frames,
  arbitration with retry, ACK, error flags, error counters and bus off; 125, 250 and 500 kbit/s; two
  ports and two threads. It does not send overload frames;
- `sw/lib/eth10.c`: 10BASE-T Ethernet. Transmit on two ports (TD+/TD-, 50 ns half-bits = 3 clocks):
  frames up to 1514 bytes + FCS, UDP/IPv4 with checksums, link pulses, late data reported. Receive
  with a third port: full-size frames, +-200 ppm clock difference, +-5 ns edge jitter, FCS checked.

Programs are built with `-flto`; all of them fit the 4 KB instruction memory. Code size
(.text): uart_hello 940 B, uart_echo 2580, spi_flash 1560, i2c_eeprom 2536, jtag_idcode
2092, swd_mem 2164, ws2812_chain 780, onewire_ds18b20 2496, ps2_keyboard 1704, nec_remote
2176, dmx_frames 996, sniff 1324, spi_target 336, i2c_target 872, all_four 3360, eth_udp
2728, eth_rx 3056, can_node 3900, and the largest, usb_keyboard, 4076 bytes.

### Protocols demonstrated (in simulation of the full chip)

Thirteen protocols: UART TX/RX, SPI controller in modes 0-3 talking to a SPI NOR flash model,
I2C controller in standard and fast mode (93.75 and 366 kHz) talking to a 24C02 EEPROM model, a JTAG host
enumerating a two-device scan chain, an SWD host reading and writing target memory through a
MEM-AP (with WAIT and FAULT handling), a WS2812 LED chain, a 1-Wire DS18B20 temperature
sensor, a PS/2 keyboard host, NEC infrared send and receive (the chip decodes its own
transmission), a DMX512 transmitter at real E1.11 timing, a low-speed USB keyboard plugged into a
model of a PC, a CAN node on a bus with other nodes, and 10BASE-T Ethernet frames sent and received.
The chip also plays the device:
an SPI target in modes 0-3 at up to 5 MHz SCK and an I2C target at 100 and 400 kHz controller
timing with clock stretching, each against a controller model. Also: the chip capturing and decoding its own UART output with the sniffer, and
UART, SPI and I2C at once on four threads (`sw/examples/all_four.c`), where each protocol's
pins change on exactly the same cycles as when it runs alone. Every wire is checked by a
device model and by sigrok's decoders, and every cocotb test passes on both Icarus and
Verilator. The core also passes the RISC-V architectural test
suite for RV32E (39/39).

## How to test

Everything goes through the SPI load/debug port (mode 0, MSB first, SCK at most clk/4):

| Frame | Bytes |
|---|---|
| WRITE | `0x02`, address (3 bytes, MSB first), data bytes… |
| READ  | `0x03`, address (3 bytes), 1 dummy byte, then data bytes on MISO… |

The address auto-increments per byte; 32-bit values are little-endian.

| SPI address | Contents |
|---|---|
| `0x00_0000` | instruction memory (4 KB) |
| `0x40_0000` | data memory (4 KB; the core sees it at `0x1000_0000`) |
| `0x80_0000` | `DBG_CTRL`: write a run mask (bit h = 1 runs thread h, 0 halts it); read = running threads |
| `0x80_0004` | `DBG_STEP`: write bit h to execute one instruction on halted thread h |
| `0x80_0010 + 4h` | `DBG_PC[h]`: PC of thread h (writable while it is stopped) |
| `0x80_0020` | `DBG_STATUS`: 3 bits per thread: 0 running, 1 halted, 2 ebreak, 3 illegal instruction, 4 misaligned, 5 access error |
| `0x80_0030` | `DBG_ID`: reads `0x4D540001` |
| `0x80_0100 + 0x40h + 4r` | register x_r of thread h (while stopped) |

Memories can only be read or written while no thread is running. Debug registers are written
as whole 32-bit words.

Quick check after reset: read `DBG_ID` and expect `0x4D540001`; `DBG_STATUS` should read
`0x249` (all four threads halted).

To run a program by hand: write the ELF's segments to memory (`.bss` as zeros), set
`DBG_PC[0]` to the entry point, write `1` to `DBG_CTRL`, and poll `DBG_STATUS`. The Python
loader `tools/mtload` does all of this:

```bash
source scripts/env.sh
make -C sw build/uart_hello.elf
# FPGA (Boolean Board, USB-UART to SPI bridge; see fpga/README.md):
PYTHONPATH=tools/mtload python -m mtload --backend fpga-uart --port /dev/ttyUSB1 sw/build/uart_hello.elf
# Simulation of the whole chip with device models and sigrok decoding:
make -C test TB=tb TESTS=test_protocols COCOTB_TEST_FILTER=test_uart_hello
make -C test TB=tb TESTS=test_all_four
```

On the Tiny Tapeout demo board, the loader uploads a small MicroPython firmware
(`tools/mtload/rp2350/mtload_fw.py`) to the RP2350, which bridges USB to the SPI port:

```bash
PYTHONPATH=tools/mtload python -m mtload --backend demoboard --port /dev/ttyACM0 sw/build/uart_hello.elf
```

(Tested against a simulated board; still to be checked on a real one, see
`tools/mtload/README.md`.) From Python the loader also gives halt, single step, PC/register
read and write, and memory read/write (`Loader.halt()`, `step(h)`, `read_reg(h, r)`, ...).

Example programs in `sw/examples/`: `blink.c` (uo_out[0] toggles every 600 cycles),
`uart_hello.c` (TX uo_out[0]), `uart_echo.c` (TX uo_out[0], RX uio[0]), `spi_flash.c`
(SCK uo_out[1], MOSI uo_out[2], CS# uo_out[3], MISO uio[1]), `i2c_eeprom.c` (SDA uio[0],
SCL uio[1], external pull-ups), `all_four.c` (UART TX uo_out[0] / RX uio[2]; SPI SCK
uo_out[1], MOSI uo_out[2], CS# uo_out[3], MISO uio[3]; I2C SDA uio[0], SCL uio[1]; blink
uio[4]), `jtag_idcode.c` (TCK uo_out[4], TDI uo_out[5], TMS uo_out[6], TDO uio[3]),
`swd_mem.c` (SWCLK uo_out[4], SWDIO uio[2] with a pull-up), `sniff.c` (UART TX uo_out[0],
captured by port 1 from the same pin), `ws2812_chain.c` (DIN uo_out[4], up to 16 LEDs),
`onewire_ds18b20.c` (DQ uio[5], open-drain, external pull-up).
Settings such as baud period or SPI mode are
variables in data memory that the host may change after loading and before starting.
More examples: `ps2_keyboard.c` (PS/2 host: CLK uio[0], DATA uio[1], open-drain, pull-ups
to the keyboard's 5 V through a level shifter), `nec_remote.c` (NEC infrared: IR LED driver
on uo_out[2], 38 kHz; IR receiver module output on uio[4]), `dmx_frames.c` (DMX512 TX on
uo_out[1] into an RS-485 driver), `usb_keyboard.c` (USB low-speed keyboard that types a line: D+
uio[0], D- uio[1]), `can_node.c` (CAN: TXD uio[7], RXD uio[6]), `eth_udp.c` (10BASE-T: UDP packets,
TD+ uo_out[0], TD- uo_out[1]), `eth_rx.c` (receives frames on uio[2] and can send them back). Target roles (the chip is the device, an outside controller
drives the clock): `spi_target.c` (SPI target, modes 0-3, a 16-byte register file: SCK
ui_in[3], MOSI ui_in[4], CS# ui_in[5], MISO uo_out[0]; ready flag on uo_out[6]; write
`[addr][data]`, read `[0x80|addr][dummy][reply]`), `i2c_target.c` (I2C target at address
0x42, 16-byte register file with pointer, repeated START and current-address reads, NACK for
other addresses, clock stretching: SDA uio[0], SCL uio[1], both open-drain with external
pull-ups).

## External hardware

- An SPI host for loading programs (the demo board's RP2350, or any USB-SPI adapter at up to
  clk/4).
- For the target-role demos: any SPI controller (up to 5 MHz SCK, 3.3 V) or I2C controller
  (pull-ups as below).
- For the demos: a USB-UART adapter (3.3 V), a SPI NOR flash (25-series), an I2C EEPROM
  (24C02-style at address 0x50) with pull-up resistors on SDA and SCL (see below), a JTAG device or an
  Arm Cortex-M target with SWD (pull-up on SWDIO), WS2812 LEDs, a DS18B20, a PS/2 keyboard
  with a level shifter, an IR LED driver and a 38 kHz IR receiver module, an RS-485 driver
  for DMX512, an LED, or a logic analyzer on the pins listed above.
- For USB: about 68 Ohm in series with D+ and D-, 1.5 kOhm from D- to 3.3 V. For CAN: a 3.3 V CAN
  transceiver. For Ethernet: a line driver, a line receiver and a 10BASE-T transformer; never connect
  the pins to the cable directly. None of the three has been tried on hardware
  (`fpga/HARDWARE_TESTS.md`).

**I2C pull-ups.** The `uio` pins use Tiny Tapeout's 4 mA IHP pad, which is weak for I2C: it
does not reach the spec's VOL <= 0.4 V at a 3 mA sink, and with 1 kOhm pull-ups the line never
reaches a valid low. Use **4.7 kOhm** pull-ups on SDA and SCL (worst-case VOL 0.22 V): standard
mode (93.75 kHz) on a bus up to about 200 pF, fast mode (366 kHz) only on a short bus (about
50 pF: short wires, one or two devices). Source: transistor-level ngspice simulation of the
PDK's pad cells over process corners (`verif/analog/README.md`).
