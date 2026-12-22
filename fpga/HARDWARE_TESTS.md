# Hardware checks: everything to test when the FPGA board is here

One list of every check that needs real hardware. Nothing in it has been done yet. Tick a box
only when the result matched, and write the date and anything odd in the results table at the end.
Whenever something new needs checking on hardware, it is added here.

You have: the FPGA board (still to come), a logic analyzer, a USB cable. Checks are grouped by what
they need, so do them in order: stages A to D need nothing else.

| Stage | What it proves | Extra parts |
|---|---|---|
| 0 | the PC is ready (can be done today) | none |
| A | the board and the chip design are alive | none |
| B | the chip computes and its ports work; the PC reads the results | none |
| C | signals on real pins, seen by the logic analyzer | none |
| D | timing and stress | none |
| E | the chip checks its own inputs | jumper wires |
| F | real devices answer | cheap modules, see each row |
| G | USB, CAN, Ethernet | breakout or adapter, see each row |
| H | the finished chip on the Tiny Tapeout demo board | only if our design is manufactured |

## Safety first

- The board's pins are **3.3 V only**. Never connect a 5 V signal or a USB cable's red wire.
- Connect grounds first: analyzer GND to Pmod A pin 5 or 11.
- Change wiring only with the board switched off. Show new wiring to someone before stage G.
- Never connect Ethernet or RS-485 lines straight to the pins: transformer or transceiver only.

## The runner

`fpga/hwrun.py` loads a program, changes its settings, runs it and prints its results:

```bash
source scripts/env.sh                      # in every new terminal, from the repository folder
python fpga/hwrun.py --id                  # default port /dev/ttyUSB1, else --port ...
python fpga/hwrun.py uart_hello --set period=521 --show sent done
```

From stage C on only the part after `python fpga/hwrun.py` is written, for example `blink --keep`.
`--keep` leaves the program running and reads nothing. `--rehearse` runs the same command on the
simulator, without a board: the expected values below come from such runs unless marked (*).

## Stage 0: prepare the PC (today)

- [ ] **0.1** Serial port permission. `id -nG` must list `dialout`; on 2026-12-22 it did **not**. Run
      `sudo usermod -aG dialout $USER`, log out and in again.
- [ ] **0.2** Python packages: `python -c "import serial, elftools"` prints nothing. (pyserial was
      missing until 2026-12-22; now installed in `tools/venv` and in `scripts/setup-tools.sh`.)
- [ ] **0.3** PulseView (free viewer for the logic analyzer, <https://sigrok.org/wiki/Downloads>) is not
      installed. Install it, plug the analyzer in, check that it is found and note its highest sample
      rate: ____ MS/s. 24 MS/s is enough for everything except Ethernet (100 MS/s).
- [ ] **0.4** Bitstreams exist: `metronome_60mhz.bit` and `metronome_50mhz.bit`. On 2026-12-22 they
      are in `.claude/worktrees/rfpipe/fpga/out/build_60/` and `build_50/`; or build again
      (`fpga/README.md`, section 1).
- [ ] **0.5** Rehearse: `python fpga/hwrun.py --memtest 2 --rehearse` says OK.

## Stage A: is it alive? (USB cable only)

- [ ] **A1** The board is the Boolean **Upgrade** version: connectors J1 and J2 are fitted.
- [ ] **A2** Program it (`fpga/README.md`, section 2). LD0 on, LD1 off, LD4 blinks about once a
      second, LD3 off.
- [ ] **A3** Hold BTN0: LD1 lights; release: off.
- [ ] **A4** `ls /dev/ttyUSB*` shows two ports. `python fpga/hwrun.py --id` prints
      `chip id 0x4D540001 OK` and four times `HALTED`. LD3 stays off.
- [ ] **A5** `python fpga/hwrun.py --memtest 20`: `0 wrong bytes OK` (all program and data memory).
- [ ] **A6** Switch the board off and on, program it again, repeat A4.

## Stage B: does it compute? (USB cable only)

- [ ] **B1** `python fpga/hwrun.py threads --show results:4` -> `results = 1 2 3 4`, all four threads
      `EBREAK` (the normal end of a program).
- [ ] **B2** `python fpga/hwrun.py port_loop --show got:4x crc:1x pulse_late` ->
      `0x31 0x32 0x33 0x34`, `0x9BE3E0A3` (the CRC-32 of "1234"), `0`.
- [ ] **B3** `python fpga/hwrun.py fpga_pins --show seen1:1x seen2:1x`: the lowest 11 bits are
      `0x2AA` and `0x555` (it reads its own outputs back). The higher bits show the open pins and the
      switches; the rehearsal gives `0x7AAA` and `0x7D55`.
- [ ] **B4** `python fpga/hwrun.py sniff --show text:s decoded:s overflowed`: both texts are
      `Sniffed by Metronome!`, `overflowed = 0`. The chip decoded its own UART line.
- [ ] **B5** The same with other settings: `--set period=521`, and `--set period=32` (the fastest the
      sniffer promises), and your own text: `--set text="Hello board\r\n"`.
- [ ] **B6** Debugger: the Python lines in `fpga/README.md` section 3: halt, single step, read a
      register while `blink` runs.
- [ ] **B7** All of B1-B4 again with the **50 MHz** bitstream (same results; only real time differs).

## Stage C: signals on the pins (logic analyzer, nothing else connected)

Pmod A: pin 1 = `uo_out[0]`, 2 = `uo_out[1]`, 3 = `uo_out[2]`, 4 = `uo_out[3]`, 7 = `uio[0]`,
8 = `uio[1]`, 9 = `uio[2]`, 10 = `uio[3]`, 5 and 11 = GND, 6 and 12 = 3.3 V.
Pmod C: 1 = `uo_out[4]`, 2 = `uo_out[5]`, 3 = `uo_out[6]`, 4 = `ui_in[3]`, 7-10 = `uio[4..7]`.
Save every capture as `docs/demo/hw/<number>.sr`.

- [ ] **C1** `blink --keep`, probe A1: square wave, 50.00 kHz, 50% duty. LD5 lit. Write down the exact
      frequency: ____ kHz (it shows how accurate the board's clock is).
- [ ] **C2** `uart_hello --set period=521 --show sent done`, probe A1. Decoder UART 115200 8N1:
      `Hello from Metronome!`; `sent = 23`, `done = 1`.
- [ ] **C3** UART formats, same probe: `--set period=6250` (9600 baud); `data_bits=7 parity=2`
      (odd); `parity=1` (even); `stop_bits=2`. Set the decoder to match: no frame or parity errors.
- [ ] **C4** `ws2812_chain --show res:2 done`, probe C1. Decoder "RGB LED (WS281x)": first frame
      `FF0000 00FF00 0000FF FFFFFF 123456`, second `000000 800001 7F55AA 0F0F0F A5C3E1`; `res = 0 0`.
      One bit is 1.25 us; high time 0.42 us for a 0 and 0.83 us for a 1.
- [ ] **C5** `dmx_frames --show done:1x t_break:3`, probe A2: `done = 0x600D`; the second break starts
      22.71 ms after the first, the third 1.205 ms after the second. Decoder DMX512: three packets, start codes 0x00,
      0x17, 0x00; the first has 512 slots starting 90, 97, 104 (each 7 more). Break 120 us, then 12 us
      high. (*)
- [ ] **C6** `nec_remote --set n_rep=1 --keep`, probe A3: 38 kHz bursts, on for a third of each
      period: 9 ms burst, 4.5 ms pause, 32 bits, then a repeat code 108 ms after the start. (*)
- [ ] **C7** `spi_flash --set period=64 --show polls done:1x` with a jumper from A8 (MISO) to GND.
      Probes A2 SCK, A3 MOSI, A4 CS#. Decoder SPI mode 0: `9F` (read ID), `06` (write enable), `05`,
      `02 00 01 20 ...` (page program), `03 00 01 20` (read). `polls = 1`, `done = 0x600D`. Repeat
      with `mode=1`, `2`, `3` and the decoder set to match.
- [ ] **C8** `i2c_eeprom --set speed=0 --show done`, probes A7 SDA, A8 SCL, 4.7 kOhm from each to 3.3 V (A6).
      Decoder I2C: address 0x51 then 0x50, each with NACK (nothing is there), clock 100 kHz. Then
      `speed=1`: 400 kHz. It repeats many times without an EEPROM (that is normal), then
      ends with `done = 1`.
- [ ] **C9** `jtag_idcode`, probes C1 TCK, C2 TDI, C3 TMS: TMS high for at least 5 clocks first (reset),
      data changes on the falling clock edge. (*)
- [ ] **C10** `swd_mem`, probes C1 SWCLK, A9 SWDIO (4.7 kOhm to 3.3 V): line reset (at least 50 ones),
      then the switch sequence `0xE79E`. (*)
- [ ] **C11** `all_four --set spi_period=32 echo_n=0 --show uart_done spi_done i2c_done blink_done`, all eight probes on Pmod A, A10 (MISO) to
      GND, pull-ups on A7 and A8: UART `4 at once`, SPI and I2C all visible **at the same time**. This
      is shot 4 of the demo video (`docs/demo/VIDEO_SCRIPT.md`): film it.

## Stage D: timing and stress (logic analyzer)

- [ ] **D1** Threads do not disturb each other: measure the UART bit time in C2 (one program alone) and
      in C11 (four at once, `uart_period` 64). Every bit is exactly `period` clocks in both.
- [ ] **D2** Long run: `blink --keep` for 30 minutes, then capture again: same frequency as C1, LD4
      still blinking.
- [ ] **D3** Loading is reliable: `for i in $(seq 50); do python fpga/hwrun.py threads --show results:4;
      done | grep -c "1 2 3 4"` prints 50.
- [ ] **D4** `--memtest 500` (about 4 MB in each direction): 0 wrong bytes.
- [ ] **D5** Press BTN0 in the middle of C11: all pins go quiet at once, and the next program loads.
- [ ] **D6** Speed limit of real pins: `uart_hello --set period=16` (3.75 Mbaud) still decodes (needs
      24 MS/s or more).

## Stage E: jumper wires

- [ ] **E1** `uart_echo --set period=521 --keep` with a 3.3 V USB-serial adapter (its TX to A7, its RX to
      A1): what you type comes back. Then paste 1000 characters: none lost. (Needs the adapter.)
- [ ] **E2** Which Pmod B pinout is right: the pin finder, `fpga/README.md` section 4. Only needed to use
      Pmods A + B side by side.
- [ ] **E3** CAN with one jumper, no CAN parts: wire C10 (TXD, `uio[7]`) to C9 (RXD, `uio[6]`) and run
      `can_node --show tx_res:2 done:1x` -> `tx_res = 2 2` (2 = nobody acknowledged, which is right: it is
      alone), `done = 0x600D`. Capture C10 at 24 MS/s, decoder CAN at 250000 bit/s: identifier 0x123 with
      data `01 02 ... 08`, then the extended identifier 0x18DAF110 with `02 10 03`, each sent three times
      with a missing acknowledge. Again with `period=480` (125 kbit/s) and `period=120` (500 kbit/s).
- Not possible on this board: `spi_target` uses `ui_in[4]` and `ui_in[5]`, which are wired to switches
  SW0 and SW1 here. It needs other pins in the C file first, or the demo board.

## Stage F: real devices (cheap modules)

All need a common ground and 3.3 V supply from the Pmod.

- [ ] **F1** SPI flash module (W25Q or similar, 3.3 V): SCK A2, MOSI A3, CS# A4, MISO A8.
      `spi_flash --show match jedec:3b done:1x` -> `match = 1`, `jedec` = the module's maker and type. **It overwrites part of the flash.** (*)
- [ ] **F2** 24C02 EEPROM + two 4.7 kOhm: SDA A7, SCL A8. `i2c_eeprom --set speed=1 --show done:1x`. (*)
- [ ] **F3** F1 and F2 together with `all_four` (MISO on A10): the best demo of the project. (*)
- [ ] **F4** DS18B20 + 4.7 kOhm on C8: `onewire_ds18b20`, temperature is plausible. (*)
- [ ] **F5** WS2812 LED strip on C1 (data through a 3.3 V to 5 V level shifter): colours as in C4. (*)
- [ ] **F6** IR LED (with a transistor) on A3 and a 38 kHz receiver module on C7: `nec_remote` receives
      its own frame, then a TV remote. (*)
- [ ] **F7** `i2c_target` with another I2C controller (a Raspberry Pi or Arduino at 3.3 V): address 0x42
      answers, 16 registers read and write. (*)
- [ ] **F8** PS/2 keyboard, JTAG and SWD targets, RS-485 DMX light: optional, wiring in the comment at
      the top of each program. (*)

## Stage G: USB, CAN and Ethernet

These drivers were added on 2026-12-22, after the chip was finished. None has been on hardware yet.

**USB keyboard** (`usb_keyboard`, 60 MHz bitstream only). Parts: USB breakout board (no need to cut the
cable), two resistors of about 68 Ohm, one of 1.5 kOhm, ideally an old USB hub between board and PC.
D+ through 68 Ohm to A7, D- through 68 Ohm to A8, 1.5 kOhm from D- (cable side) to 3.3 V (A6), GND to A5.
Leave the 5 V pin open. Start the program first, then plug the cable in.

- [ ] **G1** Click into an empty text editor, plug in: it types `hello from metronome`. (*)
- [ ] **G2** Linux: `lsusb -d 1209:0001` lists it; `sudo dmesg` names "Metronome Keyboard" without
      errors. (*)
- [ ] **G3** Caps Lock on the PC's own keyboard changes `usb_out_byte`. (*)
- [ ] **G4** Unplug and replug ten times: it works every time. `usb_errors` stays 0 or very low. (*)
- [ ] **G5** Capture D+ and D- at 24 MS/s, decoders "USB signalling" (low-speed) and "USB packet": no CRC
      errors. Measure the time from the end of a PC packet to our answer: at most 5 us (7.5 bits). (*)
- [ ] **G6** Try a Windows PC and a USB 3 port. (*)
- [ ] **G7** Signal quality with an oscilloscope, if one is available: edges clean, levels 0 and 3.3 V. On the
      real chip this matters more: its 4 mA pads are weaker than the FPGA's.

**CAN** (`can_node`). Parts: 3.3 V CAN transceiver (SN65HVD230 module) and a second CAN device (USB-CAN
adapter or a second board); 120 Ohm at both ends. TXD is `uio[7]` = C10, RXD is `uio[6]` = C9.

- [ ] **G8** Do E3 first. Then with the transceiver and the other device at 250 kbit/s: it receives our two
      frames, and `can_node --show tx_res:2 done:1x` gives `tx_res = 0 0` (both acknowledged). (*)
- [ ] **G9** `can_node --set n_tx=0 n_rx=5 --wait 30 --show rx_n`: send five frames from the other device;
      `rx_n = 5`. Then 125 and 500 kbit/s (`period=480`, `period=120`; both ends the same). (*)
- [ ] **G10** Unplug the bus while it sends: errors are reported, nothing hangs, and it works again after
      plugging in and restarting the program. (*)

**Ethernet, 10BASE-T** (`eth_udp`, `eth_rx`). Parts: a transformer socket (RJ45 "MagJack") and a line
driver/receiver; exact circuit to be written before trying. TD+ A1, TD- A2, RD A9. Seeing the signal needs
an analyzer with 100 MS/s or more.

- [ ] **G11** `eth_udp --wait 15 --show sent errors done:1x` with only the analyzer (100 MS/s or more, 200 is
      better): for 2 s only link pulses on TD+, 100 ns wide, one every 16 ms; then 10 frames, 1 s apart. In
      a frame the shortest pulse is 50 ns, TD- is always the opposite of TD+, the frame lasts 69.6 us and
      ends with TD+ high for 300 ns. `sent = 10`, `errors = 0`, `done = 0x600D`.
- [ ] **G12** `eth_udp --set burst=2 frames=3 --keep`: 9.9 us from the last data bit to the next frame. (*)
- [ ] **G13** The chip notices its own mistakes: `eth_udp --set period=2 frames=3 --wait 8 --show sent errors`:
      `errors` equals `sent` (the program cannot keep up at that speed, and says so).
- [ ] **G14** With transformer and line driver, on a PC's network port set to 10 Mbit/s full duplex: the
      link light comes on. Some 2.5 Gbit/s ports cannot do 10 Mbit/s at all: try an older one. (*)
- [ ] **G15** `nc -ul 5005` on the PC prints `Hello from Metronome, packet 0000`, `0001`, ... Wireshark shows
      no checksum errors. (*)
- [ ] **G16** `eth_rx --keep` with a line receiver on A9 (the analyzer cannot test this alone; a second board
      running `eth_udp` also works as the sender): send 1000 frames from the PC, stop, and read `good` and
      `bad`. Send them at least 1 ms apart: the program handles one frame at a time. In simulation it
      stands +-5 ns of edge jitter and loses frames from about +-8 ns, so use a short, clean cable. (*)

## Stage H: the finished chip (Tiny Tapeout demo board)

- [ ] **H1** The nine assumptions about the demo board in `tools/mtload/README.md` ("VERIFY on hardware").
- [ ] **H2** The real clock frequency, measured with C1: USB needs it within 1.5%, Ethernet within 0.01%.
- [ ] **H3** Chip ID, memory test, then stages B and C again with `--backend demoboard` (`fpga/hwrun.py`
      still needs that option).
- [ ] **H4** Highest and lowest clock at which the memory test and B1-B4 pass.
- [ ] **H5** Stage G at least for USB: the pads differ from the FPGA's.

## Results

| Check | Date | Result | Notes (settings, capture file, anything odd) |
|---|---|---|---|
| | | | |

If a check fails: note the exact command and output, save the capture, and go on with the next one that
does not depend on it. Troubleshooting for the loader: `fpga/README.md`.
