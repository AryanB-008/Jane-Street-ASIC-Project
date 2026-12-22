# Far-end device models

cocotb models of the devices the chip's C protocol drivers talk to. They do not depend on the
chip: each takes signal handles and runs as background coroutines. Self-tests:
`make -C test TB=tb_models TESTS=test_models` (bench `test/tb_models.v`, tests
`test/test_models.py`; groups `COCOTB_TEST_FILTER=test_uart|test_spi|test_i2c`).

**Pins** (`pins.py`). A pin is a whole 1-bit handle (`dut.spi_sck`) or one bit of a vector,
`(dut.uo_out, 3)` (bit 3 counted from the LSB of a `[N-1:0]` vector), so models plug
straight into `uo_out`, `uio_out`, `uio_oe` and `ui_in`. Bit writes go through a shadow copy
of the vector, so several models can drive different bits of `ui_in` at once. If a test also
writes such a vector directly, write it only before any model writes its bits.

## UART: `uart.py`
`UartDevice(dut_clk, rx_from_chip, tx_to_chip, period_cycles, bits=8, parity=None,
stop_bits=1, echo=False)`; `start()`, `send(data)`, `recv(n, timeout_ns)`, `frames`,
`errors`, `glitches`.
- 5 to 9 data bits, LSB first; parity `None`, `"even"`, `"odd"`; 1 or 2 stop bits; idle high.
- Timing is in rising edges of `dut_clk`. Receive: after a high-to-low change the start bit
  is sampled `period_cycles // 2` rising edges later (high again: dropped as a glitch), then
  every bit exactly `period_cycles` edges after the previous one. A rising edge samples the
  level just before it, so a pin that changes on the rising edge of cycle `t0 + i*P` is
  sampled at `t0 + i*P + P//2` (the chip's own receive rule). A low stop bit is a framing
  error (then it waits for the line to go high); a wrong parity bit is a parity error.
- Send: each bit lasts exactly `period_cycles` cycles, level changes right after a rising
  edge, no gap between bytes. `send(..., period_cycles=N)` sends at another rate and
  `bad_stop=True` sends a low stop bit, for error tests.
- Echo: each byte received without error is sent back, queued behind other sends.
- The self-test shows mid-bit sampling tolerates a sender 4% off and rejects 12% off.

## SPI NOR flash: `spi_flash.py`
`SpiFlash(sck, cs_n, mosi, miso, mode=0, size=4096, jedec_id=None, program_ns=2000,
erase_ns=5000, miso_idle="z")`; `mem` (bytearray, starts all 0xFF), `status`, `errors`, `log`.
- Commands: `0x9F` JEDEC ID, `0x03` read (24-bit address, wraps at the end of memory),
  `0x06` / `0x04` write enable / disable, `0x05` status (bit 0 WIP, bit 1 WEL, repeated and
  refreshed every byte), `0x02` page program (needs WEL; the address wraps inside the
  256-byte page; of more than 256 bytes the last 256 count; bits only go 1 to 0, like NOR),
  `0x20` 4 KB sector erase (needs WEL). Addresses are taken modulo `size`.
- JEDEC ID: **0x4D 0x40 0x0C** for 4 KB (0x4D = "M" for Metronome, an invented maker
  code; 0x40 memory type; last byte log2(size)), then 0xFF.
- Program / erase run when CS# rises (only on a byte boundary, else the command is dropped
  and noted in `errors`); memory changes at once, then WIP stays set for `program_ns` /
  `erase_ns` of simulated time; WIP and WEL clear together. While WIP is set every command
  but `0x05` is ignored.
- No clock of its own: reacts to SCK / CS# edges, so any SCK rate works. MOSI is sampled on
  the rising SCK edge in modes 0 and 3, falling in modes 1 and 2; MISO changes on the other
  edge with zero delay; with CPHA = 0 the first bit appears when CS# falls. MISO is
  `miso_idle` ('z' by default, or a fixed 0/1) while CS# is high and during command, address
  and unknown-command bytes. SCK not at the CPOL level when CS# falls is noted in `errors`.

## I2C EEPROM and bus: `i2c_eeprom.py`
`I2cBus(sda, scl)` resolves open-drain lines: each line is 0 if any driver pulls low, else 1
(pull-up), and the result is written to every pin listed for that line (bench wires, the
chip's `ui_in` bits). Drivers: `add_sda(drive_low=pin)` (1 = pull low) or
`add_sda(out=pin, oe=pin)` (a chip pad: pulls low when oe = 1 and out = 0). A pad with
oe = 1 and out = 1 drives a hard 1: recorded in `violations`. x/z enables count as released
(counted in `unknown`). The resolved value is written one delta step after a driver changes.

`I2cEeprom(scl, sda_in, sda_drive, addr=0x50, size=256, page=8, write_ns=1000,
scl_drive=None, stretch_ns=0)`; `mem`, `ptr`, `busy`, `writes`, `nacked_addr`, `starts`, `stops`.
- 24C02 behaviour: byte write and page write (8-byte pages; the low 3 address bits roll over
  inside the page), current-address read, random read (repeated START), sequential read
  (until the controller NACKs; the pointer wraps at the end of memory). The write happens at
  STOP; a repeated START instead aborts it. After the write the part NACKs its address for
  `write_ns` (acknowledge polling). Other addresses are NACKed and the bus is ignored until
  the next START.
- Timing: bits are sampled on SCL rising edges; SDA changes in the same time step as SCL
  falling (zero hold time and output delay); no minimum bus timing is checked, so 100 kHz,
  400 kHz or any rate works.
- Clock stretching (off by default): with `scl_drive` and `stretch_ns` > 0, SCL is held low
  for `stretch_ns` after the falling edge that ends each ACK bit (also add `scl_drive` to the
  bus with `add_scl`).

## WS2812 LED chain: `ws2812.py`
`Ws2812Chain(n_leds, f_clk=60e6, reset_us=50)` is plain Python fed with line edges in clock
cycles (`on_edge(cycle, level)`, `finish(cycle)`), so the ISS tests use it too;
`Ws2812Bench(pin, chain, clk_ns)` feeds it from a cocotb pin. Decodes bits by high time
(T0H 0.40 us / T1H 0.80 us, +-150 ns), checks the bit period (1.25 us +-600 ns) and the low
times (T0L 0.85 / T1L 0.45 us +-150 ns), latches after >= 50 us low; LED i shows bits
24i..24i+23 (G, R, B). `latched` (frames of (r, g, b)), `bits`, `errors`.

## 1-Wire DS18B20: `onewire.py`
`Ds18b20(rom=None, f_clk=60e6, temp_c16, pdh_us=30, pdl_us=120, rdv_us=15,
sample_us=(15, 60), conv_us=2000, present=True)`: event-driven core in clock cycles
(`on_edge`, `next_deadline`, `advance`, `pull`), used by the ISS tests directly and by
`OneWireBench(dut, bit, dev, clk_ns)` (cocotb: chip pad uio_out/uio_oe + device + pull-up ->
uio_in). Reset/presence, write slots sampled at 15 and 60 us (must agree), read-0 held for
`rdv_us`; ROM commands READ/SKIP/MATCH ROM; functions CONVERT T, READ SCRATCHPAD (with
CRC8), WRITE SCRATCHPAD. Checks slot >= 60 us, recovery >= 1 us, tRSTH >= 480 us, reset
<= 960 us (`errors`); `log` lists resets and commands. `crc8()` and `make_rom()` helpers.

## JTAG scan chain: `jtag_tap.py`
`JtagChain(tck, tms, tdi, tdo, taps, tdo_idle=1)` with `JtagTap(ir_len, idcode, idcode_ir)`
per device, listed from TDI to TDO; `start()`, `state`, `states`, `scans`, `errors`.
- IEEE 1149.1 16-state TAP controller per device, all moving together; TMS/TDI sampled on
  rising TCK, TDO changes on falling TCK (bit 0 of the register being shifted; else
  `tdo_idle`). Test-Logic-Reset selects IDCODE; all-ones = BYPASS, any other instruction
  also BYPASS; Capture-IR loads ...01; Capture-DR loads IDCODE or 0 (BYPASS).
- `scans`: [("IR"/"DR", TDI bits, TDO bits)] per Shift-xR visit, first bit first.

## SWD target: `swd_target.py`
`SwdTarget(swclk, host_out, host_oe, swdio, dpidr=0x2BA01477, ap_idr=0x24770011,
mem_base=0x20000000, mem_size=1024, pwrup_reads=2, ap_wait=0, corrupt_parity=0)`; `mem`
(dict of words), `packets`, `line_resets`, `selected`, `contention`, `errors`.
- Resolves SWDIO itself: host pad (out + output enable), the target, and a pull-up; both
  sides driving at once is recorded in `contention`.
- SWJ-DP: starts in JTAG mode; needs line reset + 0xE79E + line reset. SWD v1 packets with
  one-cycle turnarounds, ACK OK/WAIT/FAULT, parity both ways, DPIDR-first rule after a line
  reset; DP ABORT/CTRL-STAT (power-up ACKs)/SELECT/RDBUFF; MEM-AP CSW/TAR/DRW/IDR with
  posted reads; bus errors set STICKYERR (then FAULT until ABORT.STKERRCLR). `ap_wait` = WAIT
  answers to the first N AP accesses; `corrupt_parity` = N reads with a wrong parity bit.

## Limitations
- No setup/hold/timing-violation checks for UART/SPI/I2C; those models accept any speed
  (the WS2812 and 1-Wire models do check timing).
- SPI: single I/O only (no dual/quad, fast read 0x0B, block erase, chip erase, power-down).
- I2C: 8-bit word address only (24C01/02 sizes), no 10-bit addressing, no general call;
  arbitration between several controllers is not modelled.
- UART: no break detection, no flow control.

## USB low-speed host: `usb_host.py`

The PC's side of a low-speed USB port, written from the USB 2.0 specification: tokens, data
toggles, handshakes, bus reset and enumeration, with a settable bit clock, edge jitter and packet
spacing. It works on line levels, one `tick()` per chip clock, so the ISS tests
(`model/tests/test_usb_iss.py`) and the full-chip tests (`test/test_usb.py`) use the same model. It
records every rule the device breaks: edges off the bit grid, wrong stuffing, sync, CRC-16 or end
of packet, both ends driving at once, driving unasked. `replies` holds each answer's turnaround.

## PS/2 keyboard: `ps2_keyboard.py`
`Ps2Keyboard(clk, data, clk_drive, data_drive, cycle_ns=10, f_clk=60e6, half_us=40,
rts_delay_us=150, response_us=500, bat_us=2000, bad_parity=(), min_hold_us=1,
min_setup_us=5)`; `start()`, `send(bytes)`, `sent`, `received`, `inhibits`, `inhibited`,
`errors`, `leds`, `commands`, `host_delays`. Wire CLK/DATA with `I2cBus` (scl = CLK,
sda = DATA); `clk_drive` / `data_drive` are the model's pull-downs (1 = pull low).
- Times are real time: chip cycles from simulation time (`cycle_ns`) at `f_clk`.
- Device to host: waits for >= 50 us of idle bus, 11 bits (start, 8 data LSB first, odd
  parity, stop), CLK low/high `half_us` each, DATA changes in the middle of the high phase.
  A host holding CLK low before the 11th clock aborts the byte (sent again later).
- Host to device: request to send = CLK low (logged in `inhibits`; < 100 us is an error),
  DATA low, CLK released. After `rts_delay_us` it clocks 10 bits, reads DATA on rising
  edges, then ACKs (DATA low for an 11th clock). Checks every host DATA change is inside a
  CLK-low phase, >= `min_hold_us` after the fall and >= `min_setup_us` before the rise; stop
  bit 1; the host never pulls CLK while the device clocks.
- Keyboard commands: 0xED + LED byte, 0xF2 (0xFA 0xAB 0x83), 0xEE echo, 0xFF reset (0xFA,
  0xAA after `bat_us`; real keyboards take 500-750 ms), 0xFE resend (ahead of the queue),
  parity error -> 0xFE, others 0xFA. `bad_parity`: indices of sent bytes with a wrong parity.

## NEC infrared: `nec_ir.py`
`IrReceiverModule(led, out, unit, cycle_ns=10, carrier=1578, hold_periods=1.5, tol=0.10)`:
a TSOP-style module looking at the chip's IR LED pin; `out` (active low) is low while the
carrier is seen (from the first pulse to `hold_periods` after the last one). `analyze()`
checks every carrier pulse (period, on-time), groups bursts, decodes NEC (frames, repeat
codes) with +-`tol` limits: returns (bursts, events, errors).
`NecRemote(out, unit, cycle_ns=10)`: a remote control seen through a receiver module (active
low): `send(raw32, jitter, rng)`, `repeat()`, `idle(units)`, `send_bits([(mark, space)])`
in units of `unit` (cycles per 562.5 us; 33750 at 60 MHz, smaller for scaled tests).
`nec_raw(addr, cmd)` builds the 32 bits (addr > 0xFF: extended 16-bit address).

## DMX512 receiver: `dmx512_rx.py`
`Dmx512Receiver(line, cycle_ns=10, f_clk=60e6, bit_us=4.0, bit_tol=0.02)`; `start()`,
`decode()` -> (packets, errors), `edges`. Records every line change and decodes offline from
the first mark: BREAK >= 88 us, MAB in [8 us, 1 s), slots 250 kbaud 8N2 with every edge on
the 4 us grid (+-2%), stop bits high, mark between slots < 1 s, <= 512 slots, BREAK to BREAK
>= 1204 us. Each packet: t_break, break_us, mab_us, start_code, slots, slot_times, gaps,
mbb_us.
