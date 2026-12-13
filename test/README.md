# Sample testbench for a Tiny Tapeout project

This is a sample testbench for a Tiny Tapeout project. It uses [cocotb](https://docs.cocotb.org/en/stable/) to drive the DUT and check the outputs.
See below to get started or for more information, check the [website](https://tinytapeout.com/hdl/testing/).

## Setting up

1. Edit [Makefile](Makefile) and modify `PROJECT_SOURCES` to point to your Verilog files.
2. Edit [tb.v](tb.v) and replace `tt_um_example` with your module name.

## How to run

To run the RTL simulation:

```sh
make -B
```

To run gatelevel simulation, first harden your project and copy `../runs/wokwi/results/final/verilog/gl/{your_module_name}.v` to `gate_level_netlist.v`.

Then run:

```sh
make -B GATES=yes
```

If you wish to save the waveform in VCD format instead of FST format, edit tb.v to use `$dumpfile("tb.vcd");` and then run:

```sh
make -B FST=
```

This will generate `tb.vcd` instead of `tb.fst`.

## How to view the waveform file

Using GTKWave

```sh
gtkwave tb.fst tb.gtkw
```

Using Surfer

```sh
surfer tb.fst
```

## Gate-level simulation of the full chip (Metronome)

`scripts/gl-test.sh [netlist.v] [suite ...]` runs the full-chip suites (tt_top, system,
proto_*, i2c_*, all_four) on a gate-level netlist with `GATES=yes` (`-DGL_TEST`), the IHP
standard-cell models and the SRAM models from the PDK (`$PDK_ROOT/ihp-sg13cmos5l/libs.ref/`;
test/sram_model holds byte-identical copies). Each suite gets its own `sim_build/gl_<suite>`.
Netlist: a CI `final/nl/*.nl.v`, or a local synthesis
(`SYNTH_ONLY=1 SYNTH_STRATEGY="AREA 2" scripts/place-estimate.sh synth/out/gl_area2`).

GL note: the register file has no reset (by design). RTL runs zero it by writing the array from
cocotb; the flat netlist has no such array, so `system_util.zero_regs_gl` makes the chip zero
it: each thread runs `x1..x15 = 0; ebreak` from IMEM 0, then the chip is reset again. Without
it, tests that expect untouched registers to read 0 see the previous test's values or X.
Gate-level Icarus runs about 15x slower than RTL (~6,000 simulated ns per second).

## Verilator (faster cocotb runs)

Every cocotb bench here and in `fpga/sim` also runs under Verilator (cocotb 2.1, Verilator
from OSS CAD Suite). Add `SIM=verilator` to any `make` line; the build goes to
`sim_build/vl_<TB>` (Icarus builds stay in `sim_build/rtl_*`), so both can coexist:

```sh
make SIM=verilator TB=tb_core TESTS=test_core
make SIM=verilator TB=tb TESTS=test_system
SIM=verilator scripts/run-tests.sh      # every suite, cocotb benches on Verilator
SIM=both scripts/run-tests.sh           # every cocotb suite on Icarus and Verilator (<suite>_vl)
```

How the benches are set up for it (see `Makefile` and `verilator.vlt`):
- `--no-timing`: no delays are simulated. cocotb makes the clock and drives every input, so
  none are needed. The IHP SRAM models' `#0` A_DLY check is waived in `verilator.vlt`.
- `-DNO_WAVES` always: the benches' `$dumpfile` is skipped. For a waveform, add
  `VERILATOR_TRACE=1` (cocotb writes `dump.vcd`), and build into a fresh `SIM_BUILD`.
- `scripts/run-tests.sh` builds each bench once up front and all its suites share the build.

Differences from Icarus to keep in mind:
- Verilator is 2-state: x and z read as 0. Never-written SRAM words and registers read 0, not
  X. A 'z' that a bench model writes through `models/pins.py` (e.g. the SPI flash releasing
  MISO) is remembered there, so `Pin.raw()` still reports it.
- Several writes from Python in one time step: Icarus lets a model's value-change trigger
  see them one by one, Verilator applies them all first. Benches where a Python model watches
  Python-driven signals must not change two related lines in the same step (see the WREN
  cut-short sequence in `test_models.py`). The chip's own inputs are unaffected: the RTL only
  samples them at clock edges.
