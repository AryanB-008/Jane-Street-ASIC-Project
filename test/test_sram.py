"""mt_sram wrapper tests (Plan 1, Task 4), against the IHP behavioural model."""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    await FallingEdge(dut.clk)


async def op(dut, en=0, we=0, wmask=0, addr=0, wdata=0, sel2k=0):
    """Drive one cycle (inputs set on the falling edge) and return rdata after the next
    rising edge (both instances)."""
    await FallingEdge(dut.clk)
    dut.en.value, dut.we.value, dut.wmask.value = en, we, wmask
    dut.addr.value, dut.wdata.value, dut.sel2k.value = addr, wdata, sel2k
    await RisingEdge(dut.clk)
    await ReadOnly()
    return _u(dut.rdata1k.value), _u(dut.rdata2k.value)


def _u(v):
    """Integer value, or None while the output is still X (never read)."""
    return v.to_unsigned() if v.is_resolvable else None


def bytemask(m):
    return sum(0xFF << (8 * i) for i in range(4) if m >> i & 1)


@cocotb.test()
async def test_write_read_all_masks(dut):
    await start(dut)
    for sel in (0, 1):
        for m in range(16):
            a = 0x20 + m + (1024 if sel else 0)
            await op(dut, 1, 1, 0xF, a, 0x11223344, sel)
            await op(dut, 1, 1, m, a, 0xAABBCCDD, sel)
            r = (await op(dut, 1, 0, 0, a, 0, sel))[sel]
            exp = (0x11223344 & ~bytemask(m)) | (0xAABBCCDD & bytemask(m))
            assert r == exp, f"sel2k={sel} mask={m:04b}: {r:#x} != {exp:#x}"


@cocotb.test()
async def test_read_latency_one_cycle(dut):
    await start(dut)
    await op(dut, 1, 1, 0xF, 5, 0xCAFEF00D)
    await op(dut, 1, 1, 0xF, 6, 0x12345678)
    r = (await op(dut, 1, 0, 0, 5))[0]
    assert r == 0xCAFEF00D                     # visible right after the read edge
    await FallingEdge(dut.clk)
    dut.addr.value = 6                         # new read issued; old value until next edge
    await ReadOnly()
    assert dut.rdata1k.value.to_unsigned() == 0xCAFEF00D
    await RisingEdge(dut.clk)
    await ReadOnly()
    assert dut.rdata1k.value.to_unsigned() == 0x12345678
    # rdata holds across idle and write cycles
    assert (await op(dut, 0))[0] == 0x12345678
    assert (await op(dut, 1, 1, 0xF, 6, 0))[0] == 0x12345678


@cocotb.test()
async def test_random_1000_ops(dut):
    await start(dut)
    rng = random.Random(1234)
    # Fill both memories with known data first, so every later read has an expected value.
    model = [[rng.getrandbits(32) for _ in range(1024)], [rng.getrandbits(32) for _ in range(2048)]]
    for sel in (0, 1):
        for a, d in enumerate(model[sel]):
            await op(dut, 1, 1, 0xF, a, d, sel)
    last = [None, None]
    for _ in range(1000):
        sel = rng.randint(0, 1)
        a = rng.randrange(2048 if sel else 1024)
        kind = rng.random()
        if kind < 0.45:
            m, d = rng.randrange(16), rng.getrandbits(32)
            r = await op(dut, 1, 1, m, a, d, sel)
            model[sel][a] = (model[sel][a] & ~bytemask(m)) | (d & bytemask(m))
        elif kind < 0.9:
            r = await op(dut, 1, 0, 0, a, 0, sel)
            assert r[sel] == model[sel][a], f"sel={sel} addr={a}"
            last[sel] = r[sel]
        else:
            r = await op(dut)
        for s in (0, 1):                         # outputs hold between reads
            if last[s] is not None:
                assert r[s] == last[s]
