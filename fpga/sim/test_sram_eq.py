"""fpga/mt_sram.v (block RAM) vs the IHP macro model the chip uses: same random inputs,
rdata compared after every clock edge. Reads of never-written words are X in both (checked
as "both unresolvable"); writes, masks, idle cycles and back-to-back reads are mixed."""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge


def val(v):
    return v.to_unsigned() if v.is_resolvable else None


@cocotb.test()
async def test_lockstep_random(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    rng = random.Random(2026)
    addrs = [rng.randrange(1024) for _ in range(40)]   # small set: many hits on written words
    compared = resolved = 0
    for cycle in range(20000):
        await FallingEdge(dut.clk)
        k = rng.random()
        en = 1 if k < 0.8 else 0
        we = 1 if rng.random() < 0.4 else 0
        dut.en.value = en
        dut.we.value = we
        dut.wmask.value = rng.randrange(16)
        dut.addr.value = rng.choice(addrs) if rng.random() < 0.9 else rng.randrange(1024)
        dut.wdata.value = rng.getrandbits(32)
        await RisingEdge(dut.clk)
        await ReadOnly()
        a, b = dut.rdata_fpga.value, dut.rdata_ihp.value
        if cycle > 0:
            if a.is_resolvable or b.is_resolvable:
                assert val(a) == val(b), f"cycle {cycle}: fpga {a} ihp {b}"
                resolved += 1
            compared += 1
    assert resolved > 5000, resolved                    # the comparison was not vacuous
