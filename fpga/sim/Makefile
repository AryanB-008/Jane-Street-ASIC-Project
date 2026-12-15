# cocotb benches for the FPGA wrapper (Icarus; SIM=verilator works too, see test/Makefile). From the repo root, after source scripts/env.sh:
#   make -C fpga/sim                                   # wrapper: load blink/smoke over UART
#   make -C fpga/sim TB=tb_bridge TESTS=test_bridge    # UART->SPI bridge alone
#   make -C fpga/sim TB=tb_sram_eq TESTS=test_sram_eq  # BRAM mt_sram vs the IHP macro model
#   make -C fpga/sim TB=tb_sram TESTS=test_sram        # the chip's own SRAM tests, BRAM mt_sram
#   make -C fpga/sim TB=tb_pinfind TESTS=test_pinfind  # Pmod B pin finder (fpga/pinfind/)
# scripts/run-tests.sh runs all four.

SIM ?= icarus
TOPLEVEL_LANG ?= verilog
REPO     = $(abspath $(CURDIR)/../..)
SRC_DIR  = $(REPO)/src
FPGA_DIR = $(REPO)/fpga
TEST_DIR = $(REPO)/test
TB ?= tb_fpga
TESTS ?= test_fpga
WAVES ?= 1
ifeq ($(WAVES),0)
COMPILE_ARGS += -DNO_WAVES
endif
COMPILE_ARGS += -DSIM
# Verilator: same switches as test/Makefile (no delays, no $dumpfile, own build directories)
ifeq ($(SIM),verilator)
COMPILE_ARGS += --no-timing -DNO_WAVES $(TEST_DIR)/verilator.vlt
VL_PREFIX = vl_
endif

# The chip's RTL, minus the SRAM wrapper and macro blackboxes (fpga/mt_sram.v replaces them).
CHIP_SOURCES = project.v mt_top.v mt_spi_dbg.v mt_core.v mt_decode.v mt_alu.v mt_regfile.v \
               mt_mmio.v mt_crc.v mt_periph.v mt_ports.v mt_port.v mt_pinmux.v
BRIDGE = $(FPGA_DIR)/mt_uart.v $(FPGA_DIR)/mt_fifo.v $(FPGA_DIR)/mt_uart_spi_bridge.v
IHP_1P = $(TEST_DIR)/sram_model/RM_IHPSG13_1P_core_behavioral_bm_bist.v \
         $(TEST_DIR)/sram_model/RM_IHPSG13_1P_1024x32_c2_bm_bist.v

ifeq ($(TB),tb_fpga)
ifdef CHIP_NETLIST
# Netlist check: the chip as Vivado synthesized it (fpga/build.tcl writes chip_funcsim.v), with
# Vivado's own primitive models; the wrapper stays RTL. Icarus only. Example:
#   make -C fpga/sim CHIP_NETLIST=$PWD/fpga/out/build_60/chip_funcsim.v SIM_BUILD=sim_build/net60
XILINX_VIVADO ?= $(abspath $(dir $(shell which vivado))/..)
UNISIMS = $(XILINX_VIVADO)/data/verilog/src/unisims
VERILOG_SOURCES = $(CHIP_NETLIST) $(BRIDGE) $(FPGA_DIR)/mt_clkgen.v $(FPGA_DIR)/mt_fpga_top.v \
                  $(CURDIR)/xilinx_stubs.v $(CURDIR)/tb_fpga.v $(XILINX_VIVADO)/data/verilog/src/glbl.v
COMPILE_ARGS += -y $(UNISIMS) -s glbl
else
VERILOG_SOURCES = $(addprefix $(SRC_DIR)/,$(CHIP_SOURCES)) $(FPGA_DIR)/mt_sram.v $(BRIDGE) \
                  $(FPGA_DIR)/mt_clkgen.v $(FPGA_DIR)/mt_fpga_top.v $(CURDIR)/xilinx_stubs.v \
                  $(CURDIR)/tb_fpga.v
endif
else ifeq ($(TB),tb_pinfind)
VERILOG_SOURCES = $(FPGA_DIR)/pinfind/mt_pinfind.v $(CURDIR)/tb_pinfind.v
else ifeq ($(TB),tb_bridge)
VERILOG_SOURCES = $(BRIDGE) $(CURDIR)/tb_bridge.v
else ifeq ($(TB),tb_sram_eq)
COMPILE_ARGS += -DFUNCTIONAL
VERILOG_SOURCES = $(IHP_1P) $(FPGA_DIR)/mt_sram.v $(CURDIR)/tb_sram_eq.v
else ifeq ($(TB),tb_sram)
VERILOG_SOURCES = $(FPGA_DIR)/mt_sram.v $(TEST_DIR)/tb_sram.v
export PYTHONPATH := $(TEST_DIR):$(PYTHONPATH)
endif

SIM_BUILD ?= sim_build/$(VL_PREFIX)$(TB)
TOPLEVEL = $(TB)
COCOTB_TOPLEVEL = $(TB)
COCOTB_TEST_MODULES = $(TESTS)
RESULTS ?= results.xml
COCOTB_RESULTS_FILE = $(RESULTS)

include $(shell cocotb-config --makefiles)/Makefile.sim
