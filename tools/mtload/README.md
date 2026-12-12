# mtload — Metronome loader and debugger

Talks to the chip's SPI load/debug port (see `docs/info.md` for the protocol).

```
python -m mtload --backend sim prog.elf        # (sim backend is used from cocotb tests)
```

Backends implement one coroutine, `transfer(tx: bytes) -> bytes` (one full-duplex SPI frame
with CS_n held low):
- `SimBackend(dut, div=8)` — cocotb, bit-bangs the pins of the Tiny Tapeout top `tb`.
- `FpgaUartBackend` — Boolean Board through a UART→SPI bridge (Plan 3; framing documented
  in the class).
- `Rp2350Backend` — Tiny Tapeout demo board (Plan 3).

`FpgaUartBackend(port)` is implemented (fpga/README.md has the board steps; needs pyserial):
`python -m mtload --backend fpga-uart --port /dev/ttyUSB1 prog.elf` (with `PYTHONPATH=tools/mtload`).
Tests: `python -m pytest tools/mtload/tests`.

## Tiny Tapeout demo board (`DemoBoardBackend`, `--backend demoboard`)

The real chip is loaded from the demo board's RP2350, running Tiny Tapeout's MicroPython SDK
(`ttboard`, tt-micropython-firmware). `rp2350/mtload_fw.py` runs on the board: it selects
`tt_um_metronome_protocol_emu`, lets the RP2350 drive `ui_in`, starts the project clock
(60 MHz by default, slower with `--clock-mhz`), resets the chip and then speaks the FPGA
bridge's framing over USB serial ([len_hi, len_lo, bytes] in, len MISO bytes out), bit-banging
SPI mode 0 on ui_in[0] SCK, ui_in[1] CS_n, ui_in[2] MOSI, uo_out[7] MISO. A frame that stalls
for 100 ms is dropped before it touches the chip. Length 0 starts a command: `[0,0,0]` exit,
`[0,0,1,n_hi,n_lo]` logic capture of uo_out (`DemoBoardBackend.capture(n)`), `[0,0,2]` reset
the chip (`reset_chip()`).

```
pip install pyserial            # into tools/venv
PYTHONPATH=tools/mtload python -m mtload --backend demoboard prog.elf             # /dev/ttyACM0
PYTHONPATH=tools/mtload python -m mtload --backend demoboard --port COM5 --clock-mhz 50 prog.elf
```
The host uploads the firmware source through MicroPython's raw REPL each time (nothing to
copy). To keep it on the board instead: copy `mtload_fw.py` to the board's flash (e.g. with
Thonny or `mpremote cp`) and pass `--fw-on-board`; by hand from the REPL:
`import mtload_fw; mtload_fw.serve()`. Close other programs using the port (Thonny, the TT
Commander web page) first. `--backend rp2350` is the same thing (old name).

Tests without hardware (`tests/test_demoboard.py`): the firmware runs under CPython with a fake
`ttboard` whose pins drive a Python model of `src/mt_spi_dbg.v`, behind a fake USB port that
emulates the raw REPL, so Loader -> backend -> upload -> framing -> bit-bang -> chip is covered.

### VERIFY on hardware (assumptions about the SDK, not checked here)
Each is also marked `VERIFY` in the code. Quick check: `python -m mtload` with a tiny program,
or `Loader(DemoBoardBackend()).chip_id()` must return `0x4D540001`.
1. `from ttboard.demoboard import DemoBoard`, `DemoBoard.get()` (falls back to `DemoBoard()`).
2. `from ttboard.mode import RPMode`; `tt.mode = RPMode.ASIC_RP_CONTROL` makes the RP2350 drive
   ui_in (DIP switches off / ignored).
3. The project is `tt.shuttle.tt_um_metronome_protocol_emu` and `.enable()` selects it.
4. `tt.clock_project_PWM(hz)` starts the clock. Check the achieved frequency: 60 MHz is not an
   integer division of the RP2350's default 150 MHz system clock, so the SDK may change the
   system clock or produce a jittery clock; use `--clock-mhz 50` if in doubt.
5. `tt.reset_project(True)` holds rst_n low, `False` releases it.
6. Pins: tries callables `tt.in<i>(v)` / `tt.out<i>()` and `tt.pins.ui_in<i>` /
   `tt.pins.uo_out<i>`, else `tt.ui_in[i] = v` / `tt.uo_out[i]`; `tt.ui_in.value = x` and
   `tt.uo_out.value` read/write whole ports.
7. MicroPython USB stdio: `sys.stdin.buffer` / `sys.stdout.buffer` carry raw bytes (no CR/LF
   translation), `select.poll` works on `sys.stdin`, and `micropython.kbd_intr(-1)` stops byte
   0x03 (the READ command) from raising KeyboardInterrupt.
8. Raw REPL handshake: Ctrl-C stops the SDK's boot script, Ctrl-A gives
   `raw REPL; CTRL-B to exit\r\n>`, Ctrl-D runs the code and answers `OK`; nothing the SDK
   prints after the banner `MTLOAD-FW 1\n` (e.g. log lines from `reset_project`) lands in the
   reply stream. If log lines do appear, lower the SDK's log level in `open_board`.
9. Speed: the bit-bang loop is plain MicroPython (roughly tens of kbit/s; a 4 KB program
   should load in seconds). The capture helper samples at a few hundred kHz at best; it
   reports the elapsed time so the rate is known.
