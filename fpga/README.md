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

**Every check to do on the board, in order: [HARDWARE_TESTS.md](HARDWARE_TESTS.md)**, run with
`fpga/hwrun.py` (loads a program, changes its settings, prints its results).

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
| Pmod A (J1 lower half), pins 1-4 / 7-10 | B13 A13 B14 A14 / E12 D12 C13 C14 | schematic sheets 5 + 11 and manual Figure 7 agree pin by pin |
| Pmod C (J2 upper half), pins 1-4 / 7-10 | T6 T5 R5 T4 / R7 R6 P6 P5 | schematic sheets 5 + 12 and manual Figure 7 agree pin by pin |
| Pmod B (J1 upper half), pins 1-4 / 7-10 | B15 A15 ? ? / ? ? C17 B18 | **disagree**: pins 3, 4, 7, 8 are B17 A17 B16 A16 in the schematic, B16 A16 B17 A17 in the manual |
| I/O standard | LVCMOS33 | every bank's VCCO is on the 3.3 V rail (schematic sheet 13) |

### Pin maps

The chip's 16 Pmod signals (`uo_out[0..6]`, `ui_in[3]`, `uio[0..7]`) go to two Pmods. Which
ones is chosen at build time; the board pins above are always the same (`fpga/boolean.xdc`).

| Map | File | Build argument | Status |
|---|---|---|---|
| **A + C** (default) | `fpga/pins_ac.xdc` | (none) | **verified** (both documents agree) |
| A + B, Pmod B as in the schematic | `fpga/pins_ab_sch.xdc` | `pmodb=sch` | not verified: check with the pin finder |
| A + B, Pmod B as in the manual | `fpga/pins_ab_man.xdc` | `pmodb=man` | not verified: check with the pin finder |

Pmods A and C are on opposite sides of the board; A and B are next to each other (both on
J1), which is handier for a logic analyzer, but Pmod B's pinout is uncertain (table above). The
pin finder (section 4) tells which of the two Pmod B variants is right in two minutes on the
real board. Then delete the `## PINS_NOT_VERIFIED` line in the matching `pins_ab_*.xdc`
(only that one); `build.tcl` refuses to write a bitstream from a file that still has it.

Grouping, the same in every map: the first Pmod (A) carries `uo_out[0..3]` and `uio[0..3]`,
which are all the pins that `all_four.c`, `uart_echo.c`, `uart_hello.c`, `i2c_eeprom.c`,
`ps2_keyboard.c`, `spi_flash.c`, `dmx_frames.c` and `sniff.c` use, so one 8-channel logic
analyzer connector on Pmod A covers those demos. The second Pmod (C, or B) carries `uo_out[4..6]`,
`ui_in[3]` and `uio[4..7]` (`ws2812_chain.c`, `onewire_ds18b20.c`); `jtag_idcode.c`,
`nec_remote.c` and `swd_mem.c` use pins on both. Full table: "Pin map" below.

`build.tcl` stops before the bitstream if any port has no pin, two ports share one, or a pin
file has the `## PINS_NOT_VERIFIED` line. `-tclargs 60 check` runs everything except the
bitstream. (Our very first pin guesses, written from memory, were wrong: 11 were 7-segment
display pins and 5 were not pins of this package.)

## 1. Build the bitstream

From the repository root, with Vivado on the PATH (tested with Vivado 2026.2; the free
edition supports the XC7S50). Long runs: start them with `scripts/detach.sh` so they survive
the terminal closing.

```bash
scripts/detach.sh vivado_60 vivado -mode batch -nojournal -source fpga/build.tcl              # 60 MHz (target), Pmods A + C
scripts/detach.sh vivado_50 vivado -mode batch -nojournal -source fpga/build.tcl -tclargs 50  # 50 MHz
scripts/detach.sh vivado_ab vivado -mode batch -nojournal -source fpga/build.tcl -tclargs 60 pmodb=sch  # Pmods A + B (after the pin finder)
# timing/utilization only, no bitstream (works while pins are not verified):
vivado -mode batch -source fpga/build.tcl -tclargs 60 check
```

About 6-13 minutes per build on this machine (4 threads; `MT_VIVADO_THREADS=<n>` sets the
thread count). The script prints `Metronome @ 60 MHz: setup WNS = ... ns, hold WHS = ... ns`.
Results in `fpga/out/build_<MHz>/` (A + B maps: `build_<MHz>_ab_sch/`, `build_<MHz>_ab_man/`):

- `metronome_<MHz>mhz.bit` (`..._ab_sch.bit`, `..._ab_man.bit`) — the bitstream, only when the
  pins are verified and timing is met (an older one in the folder is deleted first)
- `timing_summary.rpt` (WNS/TNS/WHS, worst paths), `utilization.rpt`,
  `utilization_hier.rpt`, `clocks.rpt` (the MMCM clock), `io.rpt` (pins and directions),
  `drc.rpt`, `methodology.rpt`
- `chip_funcsim.v` — the synthesized chip netlist, for `fpga/sim/netlist-test.sh` (below)

The script stops before the bitstream if the pins are not verified (section 0), if a port has
no pin or two share one, or if timing is not met.

At 50 MHz every time a program sets in clock cycles runs 6/5 slower (the C library assumes
`MT_F_CLK` = 60 MHz): blink becomes 41.7 kHz instead of 50 kHz, a 115200 baud UART becomes
96000 baud. For protocol tests at 50 MHz, rebuild the C program with the right `MT_F_CLK`.

### Measured results (Vivado 2026.2, default pin map A + C)

| | 60 MHz (2026-12-22) | 50 MHz (2026-12-22) |
|---|---|---|
| Setup WNS / TNS | +0.061 ns / 0 | +1.519 ns / 0 |
| Hold WHS / THS | +0.036 ns / 0 | +0.037 ns / 0 |
| Placement strategy that met timing | ExtraTimingOpt (1st) | ExtraTimingOpt (1st) |
| Slice LUTs (of 32,600) | 5,986 (18.4%), 188 as LUT RAM | 5,981 (18.3%), 188 as LUT RAM |
| Flip-flops (of 65,200) | 2,879 (4.4%) | 2,879 (4.4%) |
| Block RAM tiles (of 75) | 3 (4%) | 3 (4%) |
| DSP48 | 0 | 0 |
| Bitstream | `fpga/out/build_60/metronome_60mhz.bit` | `fpga/out/build_50/metronome_50mhz.bit` |

A + B maps at 60 MHz (`check` mode, build of 2026-12-15, no bitstream until verified): WNS +0.007 ns, WHS +0.036 ns
for both `pmodb=sch` and `pmodb=man`. Pin finder: WNS +5.97 ns, 36 LUTs, 83 flip-flops,
`fpga/out/pinfind/pinfind.bit`.

Utilization by part: `utilization_hier.rpt`. DRC (2026-12-15 build): only PLBUFGOPT-1 at 60 MHz (a warning: `phys_opt_design`
cascaded copies of the clock buffer to fix clock skew, legal and timed). Methodology: only
SYNTH-6 (the register-file block RAM has no output register, which is how the chip's
one-cycle register read works).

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

The 60 MHz margin is small (tens of picoseconds) and depends on where the placer puts things,
which changes with the pin map and the chip: on 2026-12-15 the first placement strategy missed by
0.97 ns and the second met by +0.038 ns; on 2026-12-22 the first met by +0.061 ns. So `build.tcl` tries up to five placement strategies
(ExtraTimingOpt, ExtraNetDelay_high, Explore, AltSpreadLogic_high, EarlyBlockPlacement) from the
same synthesis and stops at the first that meets timing; each extra try adds ~5-8 minutes. If a later change to the chip makes 60 MHz
fail, in order of preference: (1) build at 50 MHz (+1.52 ns margin), or remove `keep_hierarchy` in `mt_fpga_top.v`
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

Slow: netlist simulation is far slower than RTL (system suite ~18 min, the wrapper bench and
the protocol suites 1-2.5 hours each); start it with `scripts/detach.sh`. Results on the 60 MHz netlist,
2026-12-14 and again on the build of 2026-12-22: **all PASS** — tt_top 1/1, system 12/12, proto_spi 8/8, proto_uart_echo
10/10, proto_uart_hello 8/8, proto_uart_tx 2/2, proto_uart_rx 1/1, i2c_sim 2/2, all_four 5/5,
FPGA wrapper bench 5/5. On the 50 MHz netlist: tt_top 1/1 and the wrapper bench 5/5 PASS.
(The chip logic is the same in every pin map; only the pin placement differs.)

## 2. Program the board (owner steps, when it arrives)

1. Check that the board is the **Upgrade** version (Pmod+ connectors J1 and J2 fitted). The
   default pin map (Pmods A + C) is verified; for the adjacent Pmods A + B, do section 4 first.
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
6. `vivado -mode batch -source fpga/program.tcl` (or `-tclargs 50`, or `-tclargs <path to a
   .bit>` for an A + B build or the pin finder). It prints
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
cycles: Pmod **A pin 1** carries a 50 kHz square wave (scope or logic analyzer), and **LD5**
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

## 4. Pin finder: which Pmod B pinout is right (2 minutes, optional)

Only needed to use the adjacent Pmods A + B. The schematic and the manual disagree on Pmod B
pins 3, 4, 7 and 8. The pin finder is a separate tiny bitstream (`fpga/pinfind/`) that makes
every candidate pin say its own FPGA pin name:

- each of the 8 candidate balls (B15 A15 B16 A16 B17 A17 C17 B18) sends its name over and over
  as 9600-baud UART text (8N1): `B16` CR LF `B16` CR LF ...
- a jumper wire from a Pmod B pin to **Pmod A pin 1** (verified, ball B13) lights the LED of
  the ball that pin is on.

Steps:

1. Build it once: `vivado -mode batch -source fpga/pinfind/build.tcl` (2-3 minutes) ->
   `fpga/out/pinfind/pinfind.bit`.
2. Program it: `vivado -mode batch -source fpga/program.tcl -tclargs fpga/out/pinfind/pinfind.bit`.
   LD15 blinks (heartbeat).
3. **With a jumper wire (no instrument):** connect Pmod B **pin 3** to Pmod A **pin 1**. Exactly
   one of LD0..LD7 lights:

   | LED | LD0 | LD1 | LD2 | LD3 | LD4 | LD5 | LD6 | LD7 |
   |---|---|---|---|---|---|---|---|---|
   | ball | B15 | A15 | B16 | A16 | B17 | A17 | C17 | B18 |

   **LD2 (B16) -> the manual is right (`pmodb=man`); LD4 (B17) -> the schematic is right
   (`pmodb=sch`).** Repeat for pins 4, 7, 8 to be sure (manual: A16, B17, A17 = LD3, LD4, LD5;
   schematic: A17, B16, A16 = LD5, LD2, LD3), and pins 1, 2, 9, 10 should give LD0, LD1, LD6,
   LD7 in both. LD13 lit and no LD0..7: the wire carries something that is no candidate (wrong
   pin); nothing lit: nothing connected.
   **Or with the logic analyzer:** channels on Pmod B pins 1-4 and 7-10, UART decoder 9600 8N1
   on each: every channel prints its ball name.
4. In the matching `fpga/pins_ab_sch.xdc` or `fpga/pins_ab_man.xdc`, delete the line
   `## PINS_NOT_VERIFIED` (not in the other one), note the date in that file's header, and build
   with `-tclargs 60 pmodb=sch` (or `man`). Program that bitstream (`fpga/out/build_60_ab_sch/
   metronome_60mhz_ab_sch.bit`) as in section 2.

The pin finder has its own simulation test (`make -C fpga/sim TB=tb_pinfind TESTS=test_pinfind`):
names on every pin, the jumper lights exactly the right LED, no LED for an open or foreign
signal.

## Pin map

GPIO numbers are the ones used in C (`MT_PIN_UO(n)`, `MT_PIN_UIO(n)`, `MT_PIN_UI(n)`).

| Pmod pin (default A + C) | A + B maps | FPGA pin (A + C) | Chip pin | GPIO | Direction |
|---|---|---|---|---|---|
| A1, A2, A3, A4 | same | B13 A13 B14 A14 | `uo_out[0..3]` | 0..3 | out |
| A7, A8, A9, A10 | same | E12 D12 C13 C14 | `uio[0..3]` | 7..10 | in/out (per pin, `uio_oe`) |
| C1, C2, C3 | B1, B2, B3 | T6 T5 R5 | `uo_out[4..6]` | 4..6 | out |
| C4 | B4 | T4 | `ui_in[3]` | 15 | in |
| C7, C8, C9, C10 | B7, B8, B9, B10 | R7 R6 P6 P5 | `uio[4..7]` | 11..14 | in/out (per pin, `uio_oe`) |
| SW0..SW3 | | V2 U2 U1 T2 | `ui_in[4..7]` | 16..19 | in |
| (internal: UART bridge) | | | `ui_in[0]` SCK, `ui_in[1]` CS_n, `ui_in[2]` MOSI, `uo_out[7]` MISO | — | SPI load port |
| BTN0 | | J2 | `rst_n` (pressed = reset) | — | in |

Pmod A is the lower half of expansion connector J1, Pmod B its upper half, Pmod C the upper
half of J2. The reference manual's Figure 7 shows where pin 1 of each Pmod is on the board.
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
