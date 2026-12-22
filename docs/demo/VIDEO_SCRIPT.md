# Demo video script (3-5 minutes)

Goal: show in under five minutes that Metronome (1) is programmed in plain C, (2) runs several
protocols at once with exact, identical timing, (3) can decode its own bus, and (4) is verified
by several independent checks.

Each shot is marked:

- **[SIM]**: can be recorded now on the development PC (terminal, simulation, pictures).
- **[HW]**: needs the real hardware: the Boolean Board FPGA with a logic analyzer, or later the
  Tiny Tapeout demo board with the chip. The owner records these.

Pictures already made from the simulation recordings (in `docs/demo/img/`, PNG and SVG):

| File | Shows |
|---|---|
| `all_four_together.png` | `all_four.c`: UART (banner, then echo), SPI flash session and I2C EEPROM session at the same time; UART bytes decoded above the trace |
| `all_four_zoom.png` | the same run zoomed in to about 28 us: the three protocols side by side, bit by bit |
| `sniff_self_capture.png` | `sniff.c`: the UART pad waveform and the waveform rebuilt from the chip's own edge time stamps, both decoded |

How they were made (re-run after a new simulation; the VCD files are written by the benches
into `test/sim_build/`, one VCD time unit = one clock cycle):

```bash
source scripts/env.sh
make -C test TB=tb TESTS=test_all_four WAVES=0 SIM_BUILD=sim_build/rtl_all_four   # ~1-2 min
make -C test TB=tb TESTS=test_sniff WAVES=0 SIM_BUILD=sim_build/rtl_sniff
PY=tools/tt-venv/bin/python        # any Python 3; this one has cairosvg, so PNGs are written too
V=test/sim_build
$PY scripts/render-waves.py docs/demo/img/all_four_together.svg \
    --title "all_four.c: UART, SPI and I2C at the same time, each on its own thread (full-chip simulation)" \
    --from 117000 --to 133000 --uart "UART TX:64" \
    "$V/all_four_vcd/uart_together.vcd:tx:UART TX" "$V/all_four_vcd/uart_together.vcd:rx:UART RX" \
    "$V/all_four_vcd/spi_together.vcd:cs:SPI CS#" "$V/all_four_vcd/spi_together.vcd:sck:SPI SCK" \
    "$V/all_four_vcd/spi_together.vcd:mosi:SPI MOSI" "$V/all_four_vcd/spi_together.vcd:miso:SPI MISO" \
    "$V/all_four_vcd/i2c_together.vcd:scl:I2C SCL" "$V/all_four_vcd/i2c_together.vcd:sda:I2C SDA"
$PY scripts/render-waves.py docs/demo/img/all_four_zoom.svg \
    --title "all_four.c, zoomed in: SPI, I2C and UART running side by side, each on its own thread" \
    --from 119600 --to 121300 \
    "$V/all_four_vcd/uart_together.vcd:tx:UART TX" "$V/all_four_vcd/spi_together.vcd:cs:SPI CS#" \
    "$V/all_four_vcd/spi_together.vcd:sck:SPI SCK" "$V/all_four_vcd/spi_together.vcd:mosi:SPI MOSI" \
    "$V/all_four_vcd/i2c_together.vcd:scl:I2C SCL" "$V/all_four_vcd/i2c_together.vcd:sda:I2C SDA"
# the rebuilt waveform starts at a different time origin (the chip's NOW counter):
# shift it so its first edge lines up with the pad's first edge (564830 - 83496)
$PY scripts/render-waves.py docs/demo/img/sniff_self_capture.svg \
    --title "sniff.c: the pad waveform (top) and the waveform rebuilt from the chip's own edge time stamps (bottom)" \
    --from 564700 --to 570000 --uart "UART TX pad:32" --uart "rebuilt:32" \
    "$V/protocols_vcd/sniff_P32_24.vcd:tx:UART TX pad" \
    "$V/protocols_vcd/sniff_P32_24_captured.vcd:tx:rebuilt:481334"
```

The cycle numbers above (`--from`, `--to`, the shift) fit the recordings of 2026-12-15; after a
bench change, look at the first `#` time in each VCD and adjust. For a live waveform shot,
open the same VCDs in GTKWave (`gtkwave test/sim_build/all_four_vcd/spi_together.vcd`) or
PulseView (File > Import > Value Change Dump), and add sigrok's UART/SPI/I2C decoders there.

---

## Shot list

Times are a guide; total about 4 minutes.

### 1. Title and the idea (0:00-0:25) [SIM]

Screen: the repository README top, then the one-line idea.

Narration:
> "This is Metronome, a protocol emulator chip for Tiny Tapeout on IHP's 130 nm process. It
> has no UART, SPI or I2C block. Instead it has a small four-thread RISC-V core and four
> generic timed ports. You write each protocol in C. The rule is: hardware owns timing, C owns
> logic. C says what goes on a pin and at which clock cycle, and the port does it on exactly
> that cycle."

### 2. A protocol in C (0:25-1:00) [SIM]

Screen: editor with `sw/examples/all_four.c` (scroll the header comment: four threads, port
budget), then `sw/lib/uart.c` briefly. Then the terminal:

```bash
source scripts/env.sh
make -C sw build/all_four.elf
riscv-none-elf-size sw/build/all_four.elf      # .text about 3.4 KB of the 4 KB instruction memory
```

Narration:
> "This one program runs four jobs at once, one per hardware thread: a UART, a SPI flash
> session, an I2C EEPROM session and a blinking LED. It is built with a stock RISC-V GCC. The
> whole thing, drivers included, fits in 4 kilobytes."

### 3. Four protocols at once, in simulation (1:00-1:45) [SIM]

Screen: terminal running the full-chip test (speed the recording up), then the pictures.

```bash
make -C test TB=tb TESTS=test_all_four WAVES=0 SIM_BUILD=sim_build/rtl_all_four
grep "identical" test/sim_build/logs/all_four.log 2>/dev/null || true   # or read the lines in the terminal
```

The log ends with lines like `spi alone == together: 874 pin changes identical to the
picosecond` and `TESTS=5 PASS=5 FAIL=0`. Show `docs/demo/img/all_four_together.png`, then
`all_four_zoom.png`.

Narration:
> "Here is the whole chip in simulation, loaded over its SPI port exactly as on silicon. A
> flash model, an EEPROM model and a UART model sit on the pins, and sigrok's decoders read
> the wires as a second, independent check. Then the bench runs each protocol alone and
> compares: every pin change happens on exactly the same cycle whether the other three
> threads run or not. The threads cannot disturb each other's timing."

### 4. The same program on real hardware with a logic analyzer (1:45-2:45) [HW]

Hardware: Boolean Board with the 60 MHz bitstream (`fpga/README.md`, sections 1-3), an
8-channel logic analyzer on **Pmod A** (one connector covers every `all_four.c` pin),
optionally a 25-series SPI flash and a 24C02 EEPROM breakout with 4.7 kOhm pull-ups on SDA and
SCL (without them the waveforms still appear, but the I2C address is not acknowledged and the
flash data is meaningless).

| Analyzer channel | Pmod A pin | Chip pin | Signal in `all_four.c` |
|---|---|---|---|
| D0 | A1 | `uo_out[0]` | UART TX |
| D1 | A2 | `uo_out[1]` | SPI SCK |
| D2 | A3 | `uo_out[2]` | SPI MOSI |
| D3 | A4 | `uo_out[3]` | SPI CS# |
| D4 | A7 | `uio[0]` | I2C SDA |
| D5 | A8 | `uio[1]` | I2C SCL |
| D6 | A9 | `uio[2]` | UART RX (input; echo bytes from a USB-UART, or leave and set `echo_n = 0`) |
| D7 | A10 | `uio[3]` | SPI MISO (input) |
| GND | A5 or A11 | GND | |

The blink is on `uio[4]` = Pmod **C7** (LED to 3.3 V through a resistor, it pulls low).

A cheap 24 MHz analyzer cannot follow SPI at the default `spi_period = 8` (7.5 MHz SCK), so
slow it down for the camera, and skip the echo if no USB-UART is wired to A9. Settings are
variables in data memory, patched after loading and before starting:

```python
# run from the repository root:  python demo_all_four.py   (needs pyserial, pyelftools)
import asyncio, sys
from elftools.elf.elffile import ELFFile
sys.path.insert(0, "tools/mtload")
from mtload import Loader, core_to_spi
from mtload.backends import FpgaUartBackend

ELF = "sw/build/all_four.elf"
PATCH = {"spi_period": 32, "echo_n": 0}        # 1.9 MHz SCK; no UART echo

def sym(name):
    with open(ELF, "rb") as f:
        return ELFFile(f).get_section_by_name(".symtab").get_symbol_by_name(name)[0]["st_value"]

async def main():
    ld = Loader(FpgaUartBackend("/dev/ttyUSB1"))
    print(hex(await ld.chip_id()))             # 0x4d540001
    await ld.load_elf(ELF)
    for name, value in PATCH.items():          # DMEM address as the core sees it -> SPI address
        await ld.write_word(core_to_spi(sym(name)), value)
    await ld.run(1)                            # thread 0 starts threads 1-3 itself
    await asyncio.sleep(0.5)
    print(await ld.status())
asyncio.run(main())
```

(Or without patching: `PYTHONPATH=tools/mtload python -m mtload --backend fpga-uart --port
/dev/ttyUSB1 sw/build/all_four.elf`, with a fast enough analyzer and a USB-UART sending 8
bytes at 937,500 baud into A9.)

Capture in PulseView (trigger on D3 falling, 24 MHz or more, a few million samples) with the
UART (937500 baud), SPI (CS# active low, mode 0) and I2C decoders. Or from the command line:

```bash
sigrok-cli -d fx2lafw --config samplerate=24m --samples 4m --triggers D3=f \
  -P uart:tx=D0:baudrate=937500 -P spi:clk=D1:mosi=D2:miso=D7:cs=D3 -P i2c:sda=D4:scl=D5 \
  -A uart=tx-data,spi=mosi-data,i2c=address-write:data-write
```

Screen: PulseView with the three decoders running on one capture, zoom in where they overlap;
the board's LEDs (LD5..LD15 show pin activity).

Narration:
> "This is the same RTL on an FPGA board, loaded with the same tool over USB. One logic
> analyzer on one connector sees all three protocols at once, and the analyzer's own decoders
> read the UART text, the SPI flash commands and the I2C EEPROM transactions."

Later, with the real chip: the same steps with `--backend demoboard --port /dev/ttyACM0` and
the analyzer on the demo board's output and bidirectional Pmods (`tools/mtload/README.md`).

### 5. The chip decodes its own bus (2:45-3:20) [SIM now; HW optional]

Screen [SIM]: `sw/examples/sniff.c` header comment, then `docs/demo/img/sniff_self_capture.png`,
then the bench:

```bash
make -C test TB=tb TESTS=test_sniff WAVES=0 SIM_BUILD=sim_build/rtl_sniff
```

Narration:
> "Any port can also act as a logic analyzer. Here one thread sends text over UART, and a
> second thread records every edge on that same pin with its exact clock cycle, then decodes
> the bytes in C from those time stamps alone. The top trace is the real pin; the bottom one
> is rebuilt from what the chip recorded. They match edge for edge, and sigrok decodes both
> to the same text."

[HW] optional: load `sniff.c` on the board, then read back what the chip decoded:

```python
# after load_elf(...) and run(1) as above, with ELF = "sw/build/sniff.elf" and no PATCH:
await asyncio.sleep(0.5)
await ld.halt()                                # memories are readable only while halted
n = await ld.read_word(core_to_spi(sym("n_decoded")))
text = await ld.read(core_to_spi(sym("decoded")), n)
print(n, text)                                 # 23 b'Sniffed by Metronome!\r\n'
```

### 6. Verification evidence (3:20-4:10) [SIM]

Screen: the README "Verification summary" table, then quick cuts:

```bash
scripts/run-tests.sh                 # (speed up) every suite in parallel, PASS list at the end
make -C formal                        # property proofs (or show a finished log)
scripts/arch-test.sh                  # RISC-V architectural tests: 39/39
cat mutation/RESULTS.txt | head -40   # mutation kill rates
```

Show the write-up section 5 diagram (the mermaid chart renders on GitHub).

Narration:
> "Every behaviour is checked several independent ways. A cycle-accurate Python model runs in
> lockstep with the RTL and compares every pin on every cycle. A second model, written
> separately for the GPU, agreed on a hundred thousand random programs. Formal proofs cover
> thread isolation, the timed ports and the pin mux; the core passes riscv-formal and the
> official RISC-V architectural tests. Mutation testing showed where tests were weak, and an
> equivalence check proves the synthesized netlist matches the RTL."

### 7. Close (4:10-4:30) [SIM]

Screen: the chip layout (the GDS render from the final CI build, `gds` workflow artifacts, or
the Tiny Tapeout viewer link) and the README.

Narration:
> "Thirteen protocols today, written in C, three of them after the chip was finished. Metronome:
> hardware owns timing, C owns logic. Thanks for watching."

---

## Recording checklist (owner)

- [ ] Shots 1-3, 5, 6, 7: screen recording on the development PC (terminal font large, dark
      theme off for the pictures). The simulation commands take 1-2 minutes; speed them up.
- [ ] Shot 4: Boolean Board programmed (`fpga/README.md` section 2), analyzer on Pmod A, a
      phone or camera shot of the board, then the PulseView screen recording.
- [ ] Shot 7: the final GDS picture (from the green `gds` CI run).
- [ ] Optional: repeat shot 4 on the Tiny Tapeout demo board when the chip arrives (after the
      competition deadline; not needed for the submission).
- [ ] Check the narration numbers against the final write-up before recording.
