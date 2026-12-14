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

## 0. Pins (verified)

Board: the Boolean **Upgrade** version (the Pmod+ connectors J1/J2 are only fitted on it).
Every pin in `fpga/boolean.xdc` was checked on 2026-12-14 against Real Digital's own documents,
downloaded read-only to `tools/boolean-board/` (git-ignored; re-download and compare the
SHA-256 to re-check):

| Source | URL | SHA-256 |
|---|---|---|
| official constraints file (`Boolean.xdc`) | <https://www.realdigital.org/downloads/8d5c167add28c014173edcf51db78bb9.txt> | `4ad1c2f9a5f08219b03914ae65b44e4f0382c0aa8c0f35bd4a0513b8e1c2a6d3` |
| schematic Rev V2.1 (`Boolean_schematic.pdf`) | <https://www.realdigital.org/downloads/63f9a8205ebd9c2e8c2d265ad25097dc.pdf> | `c4a874a781e60491897f2eaebf6fd5eb0c95cd983eb1cc92fc75d952b2381c4a` |
| reference manual (`Boolean_reference_manual.html`) | <https://www.realdigital.org/doc/02013cd17602c8af749f00561f88ae21> | `e617027158f126ff6748fef85fe053e0dd1e9004d6ca10e666aacfe154669d08` |
| manual Figure 7, expansion connectors (`Boolean_manual_fig7_expansion.svg`) | <https://www.realdigital.org/img/f12e7f625e1fb824f33b5953e8603bb6.svg> | `d442b85c76f2201ceb6f6aa5f999567d2f20db42056060c9b20e5722d318826e` |

| Signal | Pin(s) | Checked against |
|---|---|---|
| `clk100` (100 MHz) | F14 | constraints file; manual (Clock) |
| `btn_rst` (BTN0) | J2 | constraints file; schematic sheet 12. Polarity: manual — a pushbutton outputs 1 only while pressed, as the wrapper assumes |
| `sw[0..3]` | V2 U2 U1 T2 | constraints file |
| `led[0..15]` | G1 G2 F1 F2 E1 E2 E3 E5 E6 C3 B2 A2 B3 A3 B4 A4 | constraints file |
| `uart_rxd` (FPGA input) | V12 | constraints file `UART_rxd`; schematic sheet 9: the FT2232H's BDBUS0 (its TXD output) drives net UART_TXD_IN, which goes to V12 |
| `uart_txd` (FPGA output) | U11 | constraints file `UART_txd`; schematic: net UART_RXD_OUT -> FT2232H BDBUS1 (its RXD input) |
| `pmod_ja_o[0..6]`, `pmod_ja7_i` (Pmod A) | B13 A13 B14 A14 E12 D12 C13, C14 | schematic sheets 5 + 11 and manual Figure 7 agree pin by pin |
| `pmod_jc[0..7]` (Pmod C) | T6 T5 R5 T4 R7 R6 P6 P5 | schematic sheets 5 + 12 and manual Figure 7 agree pin by pin |
| I/O standard | LVCMOS33 | every bank's VCCO is on the 3.3 V rail (schematic sheet 13) |

**Why Pmod A and Pmod C (not A and B):** for Pmod B the two documents disagree. The schematic
puts B17/A17 on Pmod pins 3/4 and B16/A16 on pins 7/8; manual Figure 7 has them the other way
round. Pmods A, C and D agree in both. Pmod A is the lower half of connector J1, Pmod C the
upper half of J2. (Our very first guesses, written from memory, were wrong: 11 were
7-segment display pins and 5 were not pins of this package.)

`build.tcl` stops before the bitstream if any port has no pin, two ports share one, or the line
`## PINS_NOT_VERIFIED` is put back into `boolean.xdc`.
`vivado -mode batch -source fpga/build.tcl -tclargs 60 check` runs everything except the
bitstream.

## 1. Build the bitstream

From the repository root, with Vivado on the PATH (tested with Vivado 2026.2; the free
edition supports the XC7S50). Long runs: start them with `scripts/detach.sh` so they survive
the terminal closing.

```bash
scripts/detach.sh vivado_60 vivado -mode batch -nojournal -source fpga/build.tcl              # 60 MHz (target)
scripts/detach.sh vivado_50 vivado -mode batch -nojournal -source fpga/build.tcl -tclargs 50  # 50 MHz
# timing/utilization only, no bitstream (works while the pins are not verified):
vivado -mode batch -source fpga/build.tcl -tclargs 60 check
```

About 6-13 minutes per build on this machine (4 threads; `MT_VIVADO_THREADS=<n>` sets the
thread count). The script prints `Metronome @ 60 MHz: setup WNS = ... ns, hold WHS = ... ns`.
Results in `fpga/out/build_<MHz>/`:

- `metronome_<MHz>mhz.bit` — the bitstream (only when pins are verified and timing is met)
- `timing_summary.rpt` (WNS/TNS/WHS, worst paths), `utilization.rpt`,
  `utilization_hier.rpt`, `clocks.rpt` (the MMCM clock), `io.rpt` (pins and directions),
  `drc.rpt`, `methodology.rpt`
- `chip_funcsim.v` — the synthesized chip netlist, for `fpga/sim/netlist-test.sh` (below)

The script stops before the bitstream if the pins are not verified (section 0), if a port has
no pin or two share one, or if timing is not met.

At 50 MHz every time a program sets in clock cycles runs 6/5 slower (the C library assumes
`MT_F_CLK` = 60 MHz): blink becomes 41.7 kHz instead of 50 kHz, a 115200 baud UART becomes
96000 baud. For protocol tests at 50 MHz, rebuild the C program with the right `MT_F_CLK`.

### Measured results (Vivado 2026.2, 2026-12-14, `check` mode)

| | 60 MHz | 50 MHz |
|---|---|---|
| Setup WNS / TNS | +0.003 ns / 0 | +0.371 ns / 0 |
| Hold WHS / THS | +0.026 ns / 0 | +0.049 ns / 0 |
| Slice LUTs (of 32,600) | 5,820 (17.9%), 188 as LUT RAM | 5,791 (17.8%), 188 as LUT RAM |
| Flip-flops (of 65,200) | 3,588 (5.5%) | 3,582 (5.5%) |
| Block RAM tiles (of 75) | 3 (4%) | 3 (4%) |
| DSP48 | 0 | 0 |
| Bitstream | not written: Pmod pins missing (section 0) | same |

Utilization by part: `utilization_hier.rpt`. About 1,000 of the flip-flops are added by
retiming (2,580 without it). DRC: UCIO-1 (the 16 Pmod ports have no pin yet; it disappears
once section 0 is done) and, at 60 MHz, PLBUFGOPT-1 (a warning: `phys_opt_design` cascaded
copies of the clock buffer to fix clock skew, legal and timed). Methodology: only SYNTH-6 (the register-file block RAM has
no output register, which is how the chip's one-cycle register read works).

**Timing.** The longest path in the chip is in the timed ports: a port's CFG register -> the
pin-mux "claim" chain (lowest-numbered port wins a pin; 4 ports x 2 pins in series) -> the
pin level a port reads back from a `uo_out` pin (taken before the output register, by design)
-> the port's input-pin select -> the wait/sniff/start-on-event decision -> `start_time`,
`event_time`, the RX FIFO write. With Vivado's default flow that path is 21.3 ns (41 logic
levels), so 60 MHz failed by 4.8 ns (1,281 failing endpoints, all starting at port CFG
registers; the worst path not starting at CFG was -0.66 ns) and 50 MHz by 1.8 ns. Fixed in
`build.tcl` only, without touching the chip: synthesis with `-retiming -directive
PerformanceOptimized`, `opt_design Explore`, `place_design ExtraTimingOpt`, `phys_opt_design
AggressiveExplore` before and after routing, `route_design AggressiveExplore`. Retiming moves
flip-flops through the logic; the cycle-by-cycle behaviour stays the same, and
`fpga/sim/netlist-test.sh` checks that on the synthesized netlist.

The 60 MHz margin is tiny (+3 ps with `keep_hierarchy` on the chip; +22 ps without it): it
meets timing, but any change can tip it. If a later change to the chip makes 60 MHz
fail, in order of preference: (1) build at 50 MHz (+0.37 ns margin), or remove `keep_hierarchy` in `mt_fpga_top.v`
(gives up the netlist check); (2) in the chip RTL
(owner's decision, it changes the chip): compute the pin-mux claim result one cycle after a
CFG write instead of in the same cycle, or let ports read `uo_out` pins after the output
register instead of before it — either cuts the path roughly in half; (3) FPGA-only: a
multicycle constraint on the port CFG registers would close timing but is not exact (a pin
could misbehave for one cycle right after a CFG write), so it is not used.

### Netlist check

```bash
source scripts/env.sh
fpga/sim/netlist-test.sh 60          # or 50; after a build of that clock
```

Runs the FPGA wrapper bench and the chip's full-chip suites (system, protocols, I2C, all four
ports; the same list as `scripts/gl-test.sh`) on `fpga/out/build_<MHz>/chip_funcsim.v`, the
chip exactly as Vivado synthesized it, with Vivado's own primitive models. Logs:
`fpga/sim/sim_build/logs/net<MHz>_<suite>.log`. (The chip instance has `keep_hierarchy`, so
the netlist keeps the Tiny Tapeout ports.)

Slow: netlist simulation is far slower than RTL (system suite ~18 min, wrapper bench and the
protocol suites up to an hour or more); start it with `scripts/detach.sh`. First run
(2026-12-14, 60 MHz build): tt_top 1/1, system 12/12, proto_uart_rx 1/1 PASS; 50 MHz build:
tt_top 1/1 PASS; the other suites were still running with no failures so far (results in
`runs/net60_rest.log`, `runs/net60_all.log`, `runs/net50_quick2.log` of the agent worktree).

## 2. Program the board (owner steps, when it arrives)

1. Pins are verified (section 0). Check that the board is the **Upgrade** version (Pmod+
   connectors fitted).
2. Build: `scripts/detach.sh vivado_60 vivado -mode batch -nojournal -source fpga/build.tcl`
   and wait for `runs/vivado_60.done` (`rc=0`). The log (`runs/vivado_60.log`) must show
   `setup WNS` and `hold WHS` >= 0 and `Bitstream: .../metronome_60mhz.bit`. If 60 MHz misses
   timing, build with `-tclargs 50` and use `50` below.
3. Optional but recommended: `fpga/sim/netlist-test.sh 60` (all PASS).
4. USB cable drivers: already installed on this PC (`/etc/udev/rules.d/52-xilinx-*.rules`
   exist, checked 2026-12-14). On another Linux PC, run once as root
   `<Vivado>/data/xicom/cable_drivers/lin64/install_script/install_drivers/install_drivers`,
   then replug the board.
5. Plug the board's USB port into the PC and switch it on (power switch; the power LED lights).
6. `vivado -mode batch -source fpga/program.tcl` (or `-tclargs 50`). It prints
   `Programmed xc7s50_0 with .../metronome_60mhz.bit`. GUI alternative: Vivado -> Open
   Hardware Manager -> Open Target -> Auto Connect -> Program Device.
7. Check: **LD0** on (clock locked), **LD4** blinks about once a second (heartbeat), **LD1**
   off (reset released). Press BTN0: LD1 lights while held.
8. Go on with section 3. Programming is volatile: after a power cycle, run step 6 again.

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
| JC1, JC2, JC3, JC4 | `uio[0..3]` | 7..10 | in/out (per pin, `uio_oe`) |
| JC7, JC8, JC9, JC10 | `uio[4..7]` | 11..14 | in/out (per pin, `uio_oe`) |
| SW0..SW3 | `ui_in[4..7]` | 16..19 | in |
| (internal: UART bridge) | `ui_in[0]` SCK, `ui_in[1]` CS_n, `ui_in[2]` MOSI, `uo_out[7]` MISO | — | SPI load port |
| BTN0 | `rst_n` (pressed = reset) | — | in |

JA = Pmod A, the lower half of expansion connector J1 (FPGA pins B13 A13 B14 A14 / E12 D12 C13
C14 for JA1-4 / JA7-10); JC = Pmod C, the upper half of J2 (T6 T5 R5 T4 / R7 R6 P6 P5). The
reference manual's Figure 7 shows where pin 1 of each Pmod is on the board.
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
