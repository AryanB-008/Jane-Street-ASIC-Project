# Makefile
# See https://docs.cocotb.org/en/stable/quickstart.html for more info
#
# Default: the Tiny Tapeout top-level test (tb.v + test.py).
# Other benches: make TB=tb_sram TESTS=test_sram   (see scripts/run-tests.sh for all suites)
# Far-end device models (UART, SPI flash, I2C EEPROM; no chip): make TB=tb_models TESTS=test_models
#   one group only: add COCOTB_TEST_FILTER=test_uart (or test_spi, test_i2c) and its own SIM_BUILD=...
# UART/SPI C drivers on the full chip, checked by the device models and sigrok:
#   make TB=tb TESTS=test_protocols WAVES=0 SIM_BUILD=sim_build/rtl_proto [COCOTB_TEST_FILTER=test_spi]
# Four protocols at once (sw/examples/all_four.c), incl. each one alone vs together:
#   make TB=tb TESTS=test_all_four WAVES=0 SIM_BUILD=sim_build/rtl_all_four
# WS2812 LED chain and 1-Wire (DS18B20 model) C drivers on the full chip, with sigrok:
#   make TB=tb TESTS=test_ws2812 WAVES=0 SIM_BUILD=sim_build/rtl_ws2812
#   make TB=tb TESTS=test_onewire WAVES=0 SIM_BUILD=sim_build/rtl_onewire
# JTAG and SWD hosts (sw/examples/jtag_idcode.c, swd_mem.c) vs TAP-chain / SWD-target models:
#   make TB=tb TESTS=test_jtag_swd WAVES=0 SIM_BUILD=sim_build/rtl_jtag_swd [COCOTB_TEST_FILTER=test_swd]
# Edge capture: the chip records its own UART line (sw/examples/sniff.c):
#   make TB=tb TESTS=test_sniff WAVES=0 SIM_BUILD=sim_build/rtl_sniff
# PS/2 keyboard host, NEC infrared send/receive, DMX512 transmitter (real-time timing at 60 MHz):
#   make TB=tb TESTS=test_ps2 WAVES=0 SIM_BUILD=sim_build/rtl_ps2 [COCOTB_TEST_FILTER=test_ps2_keyboard_12k5]
#   make TB=tb TESTS=test_nec_ir WAVES=0 SIM_BUILD=sim_build/rtl_nec [COCOTB_TEST_FILTER=test_nec_realtime]
#   make TB=tb TESTS=test_dmx512 WAVES=0 SIM_BUILD=sim_build/rtl_dmx512
# 10BASE-T Ethernet transmitter (sw/lib/eth10.c) at real timing, against the receiver model:
#   make TB=tb TESTS=test_eth10 WAVES=0 SIM_BUILD=sim_build/rtl_eth10 [COCOTB_TEST_FILTER=test_eth10_udp]

# defaults
SIM ?= icarus
FST ?= -fst # Use more efficient FST format
TOPLEVEL_LANG ?= verilog
SRC_DIR = $(CURDIR)/../src
PROJECT_SOURCES = project.v sram_bb.v mt_top.v mt_spi_dbg.v mt_sram.v mt_core.v mt_decode.v mt_alu.v \
                  mt_regfile.v mt_mmio.v mt_crc.v \
                  mt_periph.v mt_ports.v mt_port.v mt_pinmux.v
TB ?= tb
TESTS ?= test

# Behavioural SRAM models (IHP), used by RTL and gate-level simulation alike
SRAM_MODELS = $(CURDIR)/sram_model/RM_IHPSG13_1P_core_behavioral_bm_bist.v \
              $(CURDIR)/sram_model/RM_IHPSG13_1P_1024x32_c2_bm_bist.v \
              $(CURDIR)/sram_model/RM_IHPSG13_1P_2048x32_c2_bm_bist.v \
              $(CURDIR)/sram_model/RM_IHPSG13_2P_core_behavioral_ideal.v \
              $(CURDIR)/sram_model/RM_IHPSG13_2P_64x32_c2.v
VERILOG_SOURCES += $(SRAM_MODELS)
COMPILE_ARGS    += -DSIM -DFUNCTIONAL
WAVES ?= 1
ifeq ($(WAVES),0)
COMPILE_ARGS    += -DNO_WAVES
endif

# Verilator (make SIM=verilator ...): 2-state, cycle-based, several times faster on long
# benches. No delays are simulated (--no-timing; cocotb makes the clock and drives every input),
# test/verilator.vlt waives the warnings this gives in simulation-only files. Waves: VCD/FST
# come from cocotb's VERILATOR_TRACE=1 (dump.vcd), so the benches' $dumpfile is skipped. Builds
# go to their own directories (vl_* instead of rtl_*), so both simulators' builds coexist.
ifeq ($(SIM),verilator)
COMPILE_ARGS    += --no-timing -DNO_WAVES $(CURDIR)/verilator.vlt
VL_PREFIX = vl_
endif

ifneq ($(GATES),yes)

# RTL simulation:
SIM_BUILD				= sim_build/$(or $(VL_PREFIX),rtl_)$(TB)
VERILOG_SOURCES += $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES))

else

# Gate level simulation:
SIM_BUILD				= sim_build/$(VL_PREFIX)gl_$(TB)
COMPILE_ARGS    += -DGL_TEST
# Cell models for the PDK in $(PDK) (ihp-sg13cmos5l or ihp-sg13g2), e.g. sg13cmos5l_stdcell.v
PDK ?= ihp-sg13cmos5l
PDK_CELL_PREFIX = $(patsubst ihp-%,%,$(PDK))
PDK_LIBS_REF = $(PDK_ROOT)/$(PDK)/libs.ref
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_io/verilog/$(PDK_CELL_PREFIX)_io.v
# Newer PDK versions ship the UDP (user-defined primitive) models in a separate file
VERILOG_SOURCES += $(wildcard $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_udp.v)
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_stdcell.v

# this gets copied in by the GDS action workflow
VERILOG_SOURCES += $(CURDIR)/gate_level_netlist.v

endif

# Allow sharing configuration between design and testbench via `include`:
COMPILE_ARGS 		+= -I$(SRC_DIR)

# Include the testbench sources:
VERILOG_SOURCES += $(CURDIR)/$(TB).v
TOPLEVEL = $(TB)
COCOTB_TOPLEVEL = $(TB)

# List test modules to run, separated by commas and without the .py suffix:
COCOTB_TEST_MODULES = $(TESTS)
# Results file: test/results.xml by default (the TT CI workflow reads it). scripts/run-tests.sh
# runs benches in parallel and gives each its own file with RESULTS=<path>.
RESULTS ?= results.xml
COCOTB_RESULTS_FILE = $(RESULTS)

# include cocotb's make rules to take care of the simulator setup
include $(shell cocotb-config --makefiles)/Makefile.sim
