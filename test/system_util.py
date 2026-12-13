"""Shared helpers for tests on the Tiny Tapeout top (`tb`)."""
import os
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "tools", "mtload"))
sys.path.insert(0, os.path.join(HERE, "..", "model"))

from mtload import Loader  # noqa: E402
from mtload.backends import SimBackend  # noqa: E402

GL = os.environ.get("GATES") == "yes"
CLK_NS = 10


def regfile_arrays(rf):
    """The memory arrays holding the register file (mt_regfile instance `rf`): the two SRAM
    macro models when USE_SRAM=1, else the flop array. Writes go to all; reads use the first."""
    if hasattr(rf, "g_sram"):
        return [rf.g_sram.u_rf1.i_SRAM_2P_behavioral.mem_arr,
                rf.g_sram.u_rf2.i_SRAM_2P_behavioral.mem_arr]
    return [rf.g_flops.rf]


async def setup(dut, div=8, zero_regs=True):
    """Clock, reset, SPI idle. Returns a Loader. In RTL runs, the register file is zeroed so
    programs that save never-written registers do not spread X through the simulation."""
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    be = SimBackend(dut, div=div)
    dut.ena.value = 1
    dut.uio_in.value = 0
    await be.idle()
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    if zero_regs and not GL:
        for arr in regfile_arrays(dut.user_project.u_top.u_core.u_rf):
            for i in range(64):
                arr[i].value = 0
    if zero_regs and GL:
        await zero_regs_gl(dut, Loader(be))
    await ClockCycles(dut.clk, 2)
    return Loader(be)


async def wait_status(ld, pred, timeout_frames=2000):
    for _ in range(timeout_frames):
        s = await ld.status()
        if pred(s):
            return s
    raise TimeoutError(f"status never matched: {s}")


async def zero_regs_gl(dut, ld):
    """Gate-level stand-in for the RTL runs' register-file zeroing. The register file has no
    reset (by design), and a flattened netlist has no array to write into, so the chip zeroes
    it itself: every thread runs `x1..x15 = 0; ebreak` from IMEM address 0, then the chip is
    reset again (PCs and thread status back to their reset values; registers keep their 0).
    The program stays in IMEM words 0..15; every test loads its own program over it."""
    from metronome.enc import EBREAK, addi
    words = [addi(r, 0, 0) for r in range(1, 16)] + [EBREAK]
    await ld.write(0x00_0000, b"".join(w.to_bytes(4, "little") for w in words))
    await ld.run(0xF)
    await wait_status(ld, lambda s: s == [2] * 4)        # all four threads at their EBREAK
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
