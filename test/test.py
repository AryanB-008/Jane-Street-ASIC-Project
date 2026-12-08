# SPDX-License-Identifier: Apache-2.0
"""Top-level sanity test. Runs for both RTL and the gate-level netlist (GATES=yes), so it only
uses the pins: reset state, SPI chip ID, status, and a small IMEM/DMEM round trip."""
import cocotb
from cocotb.triggers import ClockCycles

from system_util import setup


@cocotb.test()
async def test_project(dut):
    ld = await setup(dut, zero_regs=False)
    assert dut.uo_out.value.to_unsigned() & 0x7F == 0
    assert dut.uio_oe.value.to_unsigned() == 0
    assert await ld.chip_id() == 0x4D54_0001
    assert await ld.status() == [1, 1, 1, 1]           # all HALTED after reset
    await ld.write(0x00_0010, bytes(range(1, 9)))
    await ld.write(0x40_0020, b"\xde\xad\xbe\xef")
    assert await ld.read(0x00_0010, 8) == bytes(range(1, 9))
    assert await ld.read(0x40_0020, 4) == b"\xde\xad\xbe\xef"
    await ClockCycles(dut.clk, 10)
