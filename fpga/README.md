# Metronome on the Boolean Board (FPGA)

The same chip RTL that goes to Tiny Tapeout (`src/`), wrapped for the Real Digital Boolean
Board (AMD/Xilinx Spartan-7 XC7S50-1CSGA324, 100 MHz oscillator, USB-UART). You load C
programs from the PC over the board's USB cable with `tools/mtload`, exactly as you would on
the real chip, and watch the protocol pins on two Pmod headers.

Only three things differ from the chip:

| On the chip | On the FPGA | File |
|---|---|---|
| IHP SRAM macros (`src/mt_sram.v`) | block RAM with identical behaviour (1-cycle read, byte mask, output holds between reads) | `fpga/mt_sram.v` |
| Clock from the TT board | 100 MHz -> MMCM -> 60 MHz (or 50 MHz) | `fpga/mt_clkgen.v` |
| SPI load port driven by the RP2350 | driven by a UART->SPI bridge from the USB-UART | `fpga/mt_uart_spi_bridge.v` |

plus tristate buffers for the `uio` pins, a reset button and status LEDs (`fpga/mt_fpga_top.v`).

## 0. Pins: what is verified, what is still missing (read before building)

**Source used (2026-12-14):** Real Digital's official "Boolean constraints file", linked from
the Resources tab of <https://www.realdigital.org/hardware/boolean>:
<https://www.realdigital.org/downloads/8d5c167add28c014173edcf51db78bb9.txt>
(116 lines, CRLF, SHA-256
`4ad1c2f9a5f08219b03914ae65b44e4f0382c0aa8c0f35bd4a0513b8e1c2a6d3`). Local copy:
`tools/boolean-board/Boolean.xdc` (git-ignored; re-download and compare the checksum).

| Signal | Our pin | Official file | Result |
|---|---|---|---|
| `clk100` (100 MHz) | F14 | F14 `clk` | OK |
| `btn_rst` (BTN0) | J2 | J2 `btn[0]` | OK (polarity not in the file: pressed = 1 assumed) |
| `sw[0..3]` | V2 U2 U1 T2 | same, `sw[0..3]` | OK |
| `led[0..15]` | G1 G2 F1 F2 E1 E2 E3 E5 E6 C3 B2 A2 B3 A3 B4 A4 | same, `led[0..15]` | OK |
| `uart_rxd` / `uart_txd` | V12 / U11 | V12 `UART_rxd` / U11 `UART_txd` | OK, assuming the file names them from the FPGA side, as ours (check in the manual) |
| I/O standard | LVCMOS33 | LVCMOS33 for all of the above | OK |
| Pmod JA / JB (16 pins) | — | **not in the file at all** | **MISSING** |

Our earlier Pmod guesses were wrong: 11 of them are the 7-segment display pins (F4 F3 E4 C4 D2
C2 B1 A6 B7 A7 C7) and 5 (D4 D3 A1 B6 C6) are not even pins of this package. They are removed
from `fpga/boolean.xdc` (each line says `PACKAGE_PIN TODO`), so `build.tcl` refuses to write a
bitstream until they are filled in, and the `## PINS_NOT_VERIFIED` marker stays.

**Board version:** the Pmods are on the two "Pmod+" connectors, which only the **Upgrade**
Boolean board has; the base version ships without them (Real Digital's product page). Without
them, the wrapper would have to use other pins (the servo, audio or BLE-UART pins, for
example) for the protocol signals.

Steps to finish (owner; needs the Boolean reference manual or schematic, from the same
Resources tab, which were not downloaded yet):

1. Find the FPGA pin of each Pmod+ signal (two 12-pin halves per connector). Pick two Pmod
   ports and fill in the 16 `PACKAGE_PIN TODO` lines in `fpga/boolean.xdc` (JA pins 1-4, 7-10;
   JB pins 1-4, 7-10, in that order), turning each into
   `set_property -dict {PACKAGE_PIN <pin> IOSTANDARD LVCMOS33} [get_ports ...]`. Check that
   their bank is 3.3 V (LVCMOS33); if it is not, change IOSTANDARD to match.
2. In the manual, check the UART direction (`uart_rxd` must be the pin the FPGA receives on,
   the FTDI chip's TXD) and the BTN0 polarity (if BTN0 reads 0 when pressed, change
   `btn_s <= {btn_s[0], btn_rst}` to `~btn_rst` in `mt_fpga_top.v`).
3. Delete the line `## PINS_NOT_VERIFIED` in `fpga/boolean.xdc` and update the pin map table
   below with the real port names.

The build also stops if any port has no pin or two ports share one. Until then,
`vivado -mode batch -source fpga/build.tcl -tclargs 60 check` runs synthesis, place, route and
all reports (timing, utilization, DRC) without a bitstream; the unplaced Pmod ports are placed
by Vivado wherever it likes.

## 1. Build the bitstream

From the repository root, with Vivado (2023.x or newer; the free Standard edition supports
the XC7S50) on the PATH:

```bash
vivado -mode batch -source fpga/build.tcl                 # 60 MHz chip clock (target)
```

Takes a few minutes. Results in `fpga/out/build_60/`:

- `metronome_60mhz.bit` — the bitstream
- `timing_summary.rpt` — the script prints `setup WNS` / `hold WHS`; both must be >= 0
- `utilization.rpt`, `utilization_hier.rpt`, `clocks.rpt` (should show a 60 MHz clock from
  the MMCM), `io.rpt` (check pins and directions), `drc.rpt`, `methodology.rpt`

If timing is not met at 60 MHz the script stops before writing a bitstream. Then build at
the chip's guaranteed worst-case clock instead:

```bash
vivado -mode batch -source fpga/build.tcl -tclargs 50     # -> fpga/out/build_50/
```

At 50 MHz every time a program sets in clock cycles runs 6/5 slower (the C library assumes
`MT_F_CLK` = 60 MHz): blink becomes 41.7 kHz instead of 50 kHz, a 115200 baud UART becomes
96000 baud. For protocol tests at 50 MHz, rebuild the C program with the right `MT_F_CLK`.

## 2. Program the board

Connect the board's USB programming port, switch it on, then:

```bash
vivado -mode batch -source fpga/program.tcl               # or: -tclargs 50
```

(Or use Vivado's Hardware Manager GUI: Open Target -> Auto Connect -> Program Device.) This
is volatile: after a power cycle, program again.

After programming: **LD0** (MMCM locked) on, **LD4** blinks about once a second (heartbeat),
LD1 off (reset released).

## 3. Load and run a C program

On the PC (once): `pip install pyserial pyelftools` (into whatever Python you use;
`tools/venv` on the development machine).

Find the board's serial port: Linux `ls /dev/ttyUSB*` (the FTDI chip usually shows two;
the UART is normally the second, `/dev/ttyUSB1`), Windows Device Manager -> Ports (COMn),
macOS `/dev/tty.usbserial-*`. On Linux you may need to be in the `dialout` group.

```bash
make -C sw build/blink.elf                                 # needs the RISC-V GCC (scripts/env.sh)
PYTHONPATH=tools/mtload python -m mtload --backend fpga-uart --port /dev/ttyUSB1 sw/build/blink.elf
```

It prints the thread status (`RUNNING` for thread 0). blink toggles `uo_out[0]` every 600
cycles: Pmod **JA pin 1** carries a 50 kHz square wave (scope or logic analyzer), and **LD5**
is lit (activity on `uo_out[0]`).

Press **BTN0** to reset the chip: all threads halt, all pins go low/released, and you can
load the next program. The bridge is reset too.

From Python you can use the full debugger API (halt, step, registers, memory):

```python
import asyncio, sys; sys.path.insert(0, "tools/mtload")
from mtload import Loader
from mtload.backends import FpgaUartBackend

async def main():
    ld = Loader(FpgaUartBackend("/dev/ttyUSB1"))
    print(hex(await ld.chip_id()))          # 0x4d540001
    await ld.load_elf("sw/build/blink.elf")
    await ld.run(1)
    print(await ld.status())
asyncio.run(main())
```

## Pin map

GPIO numbers are the ones used in C (`MT_PIN_UO(n)`, `MT_PIN_UIO(n)`, `MT_PIN_UI(n)`).

| Board pin | Chip pin | GPIO | Direction |
|---|---|---|---|
| JA1, JA2, JA3, JA4 | `uo_out[0..3]` | 0..3 | out |
| JA7, JA8, JA9 | `uo_out[4..6]` | 4..6 | out |
| JA10 | `ui_in[3]` | 15 | in |
| JB1, JB2, JB3, JB4 | `uio[0..3]` | 7..10 | in/out (per pin, `uio_oe`) |
| JB7, JB8, JB9, JB10 | `uio[4..7]` | 11..14 | in/out (per pin, `uio_oe`) |
| SW0..SW3 | `ui_in[4..7]` | 16..19 | in |
| (internal: UART bridge) | `ui_in[0]` SCK, `ui_in[1]` CS_n, `ui_in[2]` MOSI, `uo_out[7]` MISO | — | SPI load port |
| BTN0 | `rst_n` (pressed = reset) | — | in |

Pmod pins 5/11 are GND and 6/12 are 3.3 V. The FPGA pins are 3.3 V only: do not connect 5 V
signals. Open-drain protocols (I2C, 1-Wire) on `uio` pins need external pull-up resistors
(e.g. 4.7 kOhm to the Pmod's 3.3 V), as on the chip.

## LEDs

| LED | Meaning |
|---|---|
| LD0 | MMCM locked (clock running) |
| LD1 | chip held in reset (BTN0 pressed, or clock not locked yet) |
| LD2 | UART -> SPI frame in progress (flickers while loading) |
| LD3 | bridge error, stays on until reset: a frame stalled for 50 ms, a UART framing error (wrong baud rate?), or reply overflow |
| LD4 | heartbeat, ~1 Hz |
| LD5..LD11 | `uo_out[0..6]`: on while the pin is high or toggled in the last ~70 ms |
| LD12..LD15 | `uio[0..3]` pad level, same stretching |

## UART -> SPI bridge protocol

1 Mbaud, 8N1, no flow control. The host sends `[len_hi, len_lo, len bytes]`; the bridge holds
CS_n low for the whole frame, clocks each byte out at SCK = clk/8 (7.5 MHz at 60 MHz, SPI
mode 0, the same timing as the simulation backend) and sends back exactly `len` bytes read
on MISO. `len = 0` does nothing. If a frame stalls for 50 ms (the PC program was killed
halfway), the bridge ends it and waits for a new header; `FpgaUartBackend` waits 100 ms when
it opens the port, so a new session always starts clean. Details:
`fpga/mt_uart_spi_bridge.v` and `FpgaUartBackend` in `tools/mtload/mtload/backends.py`.

## Troubleshooting

- `UART bridge returned 0 of N bytes`: wrong port; board not programmed; UART pins swapped
  (check `uart_rxd`/`uart_txd` in `boolean.xdc`); or BTN0 held.
- LD3 on right after loading: baud mismatch or swapped UART pins.
- `chip_id()` is not `0x4d540001`: the SPI side is wrong (bridge timing or a build that is
  not this one).
- LD0 off: the MMCM is not locking — the clock pin is wrong.

## Resource estimate (Yosys, before Vivado)

`fpga/synth_estimate.sh [60|50]` runs Yosys `synth_xilinx` on the whole wrapper. On
2026-12-11, at 60 MHz:

| Resource | Used | XC7S50 | % |
|---|---|---|---|
| LUTs (logic + LUTRAM) | ~6,400 | 32,600 | ~20% |
| Flip-flops | ~2,650 | 65,200 | ~4% |
| Block RAM (RAMB36) | 2 | 75 | 3% |
| DSP48 | 0 | 120 | 0% |

Vivado's numbers (`utilization.rpt`) are the real ones; they are usually somewhat lower than
Yosys's. There is plenty of room for an ILA (Vivado's logic analyzer core) later.

## Testing without a board (this repo's simulation)

```bash
source scripts/env.sh
make -C fpga/sim                                   # wrapper: blink, smoke, pins, reset, over the simulated UART
make -C fpga/sim TB=tb_bridge TESTS=test_bridge    # the bridge alone (timing rules, stalls, errors)
make -C fpga/sim TB=tb_sram_eq TESTS=test_sram_eq  # BRAM mt_sram vs the IHP macro model, 20k random cycles
make -C fpga/sim TB=tb_sram TESTS=test_sram        # the chip's own SRAM tests on the BRAM version
python -m pytest tools/mtload/tests                # FpgaUartBackend with a fake serial port
```

`scripts/run-tests.sh` runs all of these. The wrapper test drives the 1 Mbaud UART pin
directly and uses the real `FpgaUartBackend` code (only the serial port is replaced), with
stand-ins for the MMCM/BUFG/IOBUF primitives (`fpga/sim/xilinx_stubs.v`). What simulation
cannot check: the pin numbers, the MMCM frequency (Vivado's `clocks.rpt`), and timing
(Vivado's `timing_summary.rpt`).
