![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg) ![](../../workflows/fpga/badge.svg)

# Metronome: a protocol emulator you program in C

Metronome is a small chip that can speak almost any digital protocol (UART, SPI, I2C, JTAG,
SWD, WS2812, 1-Wire, PS/2, NEC infrared, DMX512, CAN, low-speed USB, 10 Mbit Ethernet, and new
ones written later) without any protocol-specific hardware, as the controller or, for SPI, I2C and
USB, as the device. It is our entry for the
[Jane Street protocol emulator ASIC competition](https://blog.janestreet.com/protocol-emulator-asic-competition/),
built on IHP SG13CMOS5L through [Tiny Tapeout](https://tinytapeout.com) (8x4 tiles, 60 MHz).

The idea in one line: **hardware owns timing, C owns logic.**

- A 4-thread RISC-V core (RV32E) runs your C program. Each thread gets every 4th clock, so the
  threads never slow each other down.
- Four generic **timed ports** put bits on pins at an exact clock cycle that the C code asks
  for, however fast or slow the C code itself ran. If the code is too late, a sticky `LATE`
  flag says so; timing is never silently wrong.
- Every protocol is a C file in [`sw/lib/`](sw/lib/). Several protocols can run at the same
  time on different threads, and each one's pins change on exactly the same cycles as when it
  runs alone.
- Any port can also record every edge on a pin with a time stamp, so the chip can decode its
  own bus (a built-in logic analyzer, "sniffer").
- A port can shift on another device's clock instead of its own timer, so the chip can be the
  device: an SPI target (modes 0-3, up to 5 MHz SCK) or an I2C target (address match, repeated
  START, clock stretching). Demos: `sw/examples/spi_target.c`, `sw/examples/i2c_target.c`.
- Three protocols were added **after the chip was finished**, in C only: a low-speed USB keyboard
  (`usb_keyboard.c`), a CAN node (`can_node.c`) and 10BASE-T Ethernet (`eth_udp.c`, `eth_rx.c`).
- Programs are loaded and debugged over a 4-wire SPI port (halt, single step, registers,
  memory) with the Python tool [`tools/mtload`](tools/mtload/README.md).

![UART, SPI and I2C running at the same time](docs/demo/img/all_four_together.png)

*`sw/examples/all_four.c` in a simulation of the whole chip: a UART, a SPI flash session and
an I2C EEPROM session at once, one per thread. Every wire is checked by a device model and by
sigrok's decoders.*

## What it cannot do

"Almost any protocol" has limits. The full list is in section 8 of the
[write-up](docs/writeup/WRITEUP.md).

- **Speed.** A port sends or samples at most one bit every 2 clocks (30 Mbit/s at 60 MHz). On
  another device's clock (target roles) the limit is about 5 MHz.
- **Clock recovery is done in C**, so it has limits. The Ethernet receiver loses frames when the
  edges are more than about 5 ns off (a short, clean cable), takes one frame at a time and does not
  detect collisions. CAN works up to 500 kbit/s, not at 1 Mbit/s.
- **Program size.** 4 KB of code and 4 KB of data, shared by the four threads. The USB keyboard
  fills the code memory and uses all four ports, so nothing else runs beside it.
- **Not possible:** full-speed USB (12 Mbit/s) and anything faster, such as 100 Mbit Ethernet.
- **Digital pins only.** Buses with their own voltages (RS-485, CAN, Ethernet) need an external
  transceiver or transformer.
- Everything so far is shown in simulation and on netlists, not yet on hardware.

## Documents

| Document | What is in it |
|---|---|
| [docs/info.md](docs/info.md) | Datasheet: how it works, register map, pin map, C API, how to test, external hardware |
| [docs/writeup/WRITEUP.md](docs/writeup/WRITEUP.md) | Competition write-up: design choices, verification, physical design, lessons |
| [fpga/README.md](fpga/README.md) | Running the same RTL on a Real Digital Boolean Board (Spartan-7) |
| [tools/mtload/README.md](tools/mtload/README.md) | Loader/debugger: FPGA, Tiny Tapeout demo board and simulation backends |
| [test/README.md](test/README.md) | The cocotb test benches, Icarus and Verilator, gate-level runs |
| [docs/superpowers/specs/2026-12-08-protocol-emulator-design.md](docs/superpowers/specs/2026-12-08-protocol-emulator-design.md) | Design document (source of truth for the architecture) |
| [docs/demo/VIDEO_SCRIPT.md](docs/demo/VIDEO_SCRIPT.md) | Demo video script |
| [docs/SUBMISSION_CHECKLIST.md](docs/SUBMISSION_CHECKLIST.md) | Every step to submit, and how to check each one |
| [docs/STATUS.md](docs/STATUS.md) | Progress log and decisions |

## Quick start

Everything installs into `tools/` inside the repository (no system-wide installs, no sudo).
Linux, bash. The repository path must not contain spaces.

```bash
# 1. Tools (once per machine; RISC-V GCC, Icarus, Verilator, Yosys, SymbiYosys, sigrok, ...)
scripts/setup-tools.sh
source scripts/env.sh              # in every new shell
scripts/check-tools.sh             # prints each tool's version; fails if one is missing

# 2. Tests
scripts/run-tests.sh               # every suite, in parallel (SIM=verilator is faster, SIM=both runs both)
make -C test TB=tb TESTS=test_all_four     # one demo: four protocols at once on the full chip
python -m pytest model/tests       # golden model (instruction-set simulator) and C runtime

# 3. Build a C program
make -C sw build/uart_hello.elf    # any file in sw/examples/ or sw/tests/
```

A minimal program (UART transmit at 115200 baud on `uo_out[0]`). Save it as
`sw/examples/hello.c` and build it with `make -C sw build/hello.elf`:

```c
#include "metronome.h"

int main(void) {
    mt_port_cfg_t c = { .out_pin = MT_PIN_UO(0), .in_pin = MT_PIN_NONE, .clk_pin = MT_PIN_NONE,
                        .period = 521, .width = 10, .lsb_first = 1, .idle_level = 1 };
    mt_port_config(0, &c);
    for (const char *s = "hello\r\n"; *s; s++)
        mt_port_put(0, 0x200u | ((unsigned)*s << 1));   /* start bit, 8 data bits, stop bit */
    return 0;
}
```

For real programs use the drivers in `sw/lib/` (`uart.c`, `spi.c`, `i2c.c`, ...); see the
examples in [`sw/examples/`](sw/examples/). Settings such as the baud period are plain
variables in data memory that the host may change after loading; several examples default
to short periods that suit simulation (for example `uart_hello.c`: 16 clocks per bit, 3.75
Mbaud), which a logic analyzer decodes fine.

### 4. Load and run it

```bash
# Boolean Board FPGA (bitstream and board steps: fpga/README.md)
PYTHONPATH=tools/mtload python -m mtload --backend fpga-uart --port /dev/ttyUSB1 sw/build/uart_hello.elf

# Tiny Tapeout demo board with the real chip (the RP2350 bridges USB to the SPI port)
PYTHONPATH=tools/mtload python -m mtload --backend demoboard --port /dev/ttyACM0 sw/build/uart_hello.elf
```

The loader writes the program over SPI, starts thread 0 and prints the thread status. With no
hardware, the same loader code runs inside the cocotb benches (`SimBackend`).

## Pins

| Pins | Use |
|---|---|
| `ui_in[0..2]`, `uo_out[7]` | SPI load/debug port: SCK, CS_n, MOSI, MISO |
| `uo_out[0..6]` | GPIO 0-6, outputs |
| `uio[0..7]` | GPIO 7-14, inputs or outputs, open-drain capable |
| `ui_in[3..7]` | GPIO 15-19, inputs |

Any timed port can use any pin. Full details: [docs/info.md](docs/info.md#pin-map).

## Verification summary

Each feature is checked by several independent methods, so a bug has to fool all of them.
Numbers come from the write-up and `docs/STATUS.md`, which cite the commit, log or file behind
each one.

| Check | Result | Where |
|---|---|---|
| RTL vs instruction-set simulator, every instruction and every pad every cycle | 2000/2000 core and 6000/6000 port random programs; 2,050/2,050 port programs with external clocks on the final design | [test/lockstep.py](test/lockstep.py), write-up 5.1 |
| Second simulator model written separately (PyTorch, GPU) | 100,000 programs x 6000 cycles, 0 disagreements; a later 100,000-program run including external-clock sessions: 0 disagreements | [model/gpu_port_fuzz.py](model/gpu_port_fuzz.py), write-up 5.1 |
| Protocols on the full chip, each checked by a device model and by sigrok decoders | 13 protocols + SPI/I2C target roles + sniffer + four at once, all pass (sigrok has no 10BASE-T decoder: there a second receiver model checks) | [test/](test/), write-up 4 |
| Icarus and Verilator | all 59 bench suites pass on both | [scripts/run-tests.sh](scripts/run-tests.sh), write-up 5.2 |
| riscv-formal on the core | 44/44 | [formal/](formal/), write-up 5.4 |
| Formal property proofs (thread isolation, timed port incl. external clock, pin mux, SPI port, MMIO, CRC) | proved; injected bugs caught 11/11 (port), 4/4 (pin mux) | [formal/](formal/), write-up 5.4 |
| RISC-V architectural tests (RV32E) | 39/39 tests, 156/156 checks | [verif/arch-test/README.md](verif/arch-test/README.md) |
| Code coverage (Verilator) | line 99.7%, toggle 91.8%, expression 99.5% | [scripts/coverage.sh](scripts/coverage.sh), write-up 5.5 |
| Mutation testing (mcy) | 92.5-95.5% killed; 96.9-99.5% excluding proved-equivalent mutants | [mutation/RESULTS.txt](mutation/RESULTS.txt) |
| RTL vs netlist, formal equivalence (EQY) | 1,034/1,034 partitions proved on the final post-layout netlist; 927/927 on the synthesized and post-layout netlists of 1cd0faa | [scripts/eqy.sh](scripts/eqy.sh), write-up 5.7 |
| Gate-level simulation of the final post-layout netlist | 11/11 full-chip suites pass (also on 1cd0faa) | [scripts/gl-test.sh](scripts/gl-test.sh), write-up 5.7 |
| Tiny Tapeout CI on commit 1cd0faa (before the target roles) | `gds`, `precheck`, `gl_test` and `viewer` all pass | [.github/workflows/gds.yaml](.github/workflows/gds.yaml) |
| Tiny Tapeout CI with the in-flow IR-drop report on (explore-routing 0f64e24) | `gds`, `precheck`, `gl_test` and `viewer` all pass | write-up 6.7 |
| Tiny Tapeout CI on the final design (explore-routing 66e206d, same RTL and configuration as main) | `gds` (2 h 09 min), `precheck`, `gl_test` and `viewer` all pass | write-up 6.1 |
| Local full flow of the final design | 0 routing violations, LVS, antenna and the full Tiny Tapeout precheck pass; setup met at every corner (+0.73 ns slow, +6.88 typ, +10.11 fast, 60 MHz), hold met (+0.04 ns); std-cell utilization 73.7% | [docs/STATUS.md](docs/STATUS.md), write-up 6.1 |
| IR drop | in-flow report on the final design: worst 0.35 mV VPWR, 0.47 mV VGND (typ); separate 30-case analysis of 1cd0faa: worst 2.77% of VDD | [verif/irdrop/README.md](verif/irdrop/README.md) |
| I2C pads at transistor level (ngspice, PDK models, corners) | works with 4.7 kOhm pull-ups; see datasheet | [verif/analog/README.md](verif/analog/README.md) |
| FPGA (Vivado netlist of the same RTL) | timing met at 60 MHz; all full-chip suites pass on the netlist | [fpga/README.md](fpga/README.md) |

## Repository map

| Path | Contents |
|---|---|
| `src/` | Chip RTL (Verilog), Tiny Tapeout top `tt_um_metronome_protocol_emu` in `project.v`; LibreLane config `config.json` |
| `sw/` | C runtime and protocol drivers (`lib/`), header (`include/metronome.h`), examples, C tests, Makefile |
| `model/` | Cycle-accurate Python instruction-set simulator (the reference), GPU fuzzers, pytest suites |
| `test/` | cocotb benches, device models (`models/`), sigrok decoding, lockstep harness |
| `formal/` | SymbiYosys proofs, riscv-formal harness, injected-bug checks |
| `mutation/` | mcy mutation testing setup and results |
| `verif/` | RISC-V architectural tests, ngspice pad simulation |
| `fpga/` | Boolean Board wrapper, constraints, Vivado scripts, FPGA simulation |
| `tools/mtload/` | Python loader/debugger and the demo-board firmware (`tools/` is otherwise git-ignored tool installs) |
| `scripts/` | Tool setup, test runners, netlist checks, estimators, `render-waves.py` |
| `docs/` | Datasheet, write-up, design spec and plans, demo script, submission checklist |

## Credits and license

Team: Aryan Bansal, Akshay Burela, Raghav Aggarwal.

Apache-2.0 ([LICENSE](LICENSE)). This project started from Tiny Tapeout's
[ttihp-verilog-template](https://github.com/TinyTapeout/ttihp-verilog-template); the SRAM power
integration follows
[ttihp-cmos5l-sram-example](https://github.com/TinyTapeout/ttihp-cmos5l-sram-example). How AI
assistance was used is described in section 9 of the write-up.
