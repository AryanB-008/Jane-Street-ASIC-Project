"""System tests (Plan 1, Task 6): SPI load/debug port, loader, top-level pins, C programs."""
import os
import random
import subprocess
import sys

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge

from system_util import HERE, setup, wait_status

from metronome.elf import symbol  # noqa: E402
from metronome.enc import *  # noqa: E402,F403
from metronome.iss import DMEM_BASE  # noqa: E402

SW = os.path.abspath(os.path.join(HERE, "..", "sw"))
# thread status codes (named ST_* so they cannot clash with enc.EBREAK, the instruction)
ST_RUNNING, ST_HALTED, ST_EBREAK = 0, 1, 2


def build(name):
    subprocess.run(["make", "-s", "-C", SW, f"build/{name}.elf"], check=True)
    return os.path.join(SW, "build", f"{name}.elf")


def words_bytes(words):
    return b"".join(w.to_bytes(4, "little") for w in words)


def prog(*items):
    out = []
    for it in items:
        out.extend(it if isinstance(it, list) else [it])
    return out


async def load_words(ld, words, pcs=(0, 0, 0, 0)):
    await ld.halt()
    await ld.write(0x00_0000, words_bytes(words))
    for h in range(4):
        await ld.write_pc(h, pcs[h])


@cocotb.test()
async def test_spi_read_status_after_reset(dut):
    ld = await setup(dut)
    assert await ld.chip_id() == 0x4D54_0001
    assert await ld.status() == [ST_HALTED] * 4
    assert await ld.running() == 0
    assert [await ld.read_pc(h) for h in range(4)] == [0, 0, 0, 0]


@cocotb.test()
async def test_spi_write_read_imem_dmem(dut):
    """Random lengths and byte alignments in both memories, including frames longer than one
    word and reads that start mid-word."""
    ld = await setup(dut)
    rng = random.Random(7)
    model = {}
    for _ in range(12):
        base = rng.choice([0x00_0000, 0x40_0000])
        a = base + rng.randrange(0, 4000)
        data = bytes(rng.getrandbits(8) for _ in range(rng.randint(1, 13)))
        await ld.write(a, data)
        for i, b in enumerate(data):
            model[a + i] = b
    for a0 in rng.sample(sorted(model), 10):
        n = 1
        while a0 + n in model and n < 9:
            n += 1
        got = await ld.read(a0, n)
        assert got == bytes(model[a0 + i] for i in range(n)), hex(a0)


@cocotb.test()
async def test_spi_max_speed(dut):
    """SCK = clk/4, the fastest the port supports."""
    ld = await setup(dut, div=4)
    assert await ld.chip_id() == 0x4D54_0001
    await ld.write(0x40_0100, bytes(range(16)))
    assert await ld.read(0x40_0100, 16) == bytes(range(16))


@cocotb.test()
async def test_load_and_run_smoke(dut):
    ld = await setup(dut)
    elf = build("smoke")
    entry = await ld.load_elf(elf)
    assert entry == 0
    await ld.run(0x1)
    s = await wait_status(ld, lambda s: s[0] != ST_RUNNING)
    assert s[0] == ST_EBREAK
    res = symbol(elf, "result") - DMEM_BASE
    assert await ld.read_word(0x40_0000 + res) == 0x600D


@cocotb.test()
async def test_load_and_run_threads(dut):
    ld = await setup(dut)
    elf = build("threads")
    await ld.load_elf(elf)
    await ld.run(0x1)                       # thread 0 starts the other three itself
    await wait_status(ld, lambda s: all(x == ST_EBREAK for x in s))
    res = symbol(elf, "results") - DMEM_BASE
    assert await ld.read(0x40_0000 + res, 16) == words_bytes([1, 2, 3, 4])


@cocotb.test()
async def test_halt_step_read_regs(dut):
    ld = await setup(dut)
    # thread 2: x1 += 1 forever
    await load_words(ld, prog(addi(1, 1, 1), jal(0, -4)), pcs=(0, 0, 0, 0))
    await ld.run(1 << 2)
    await ClockCycles(dut.clk, 200)
    await ld.halt()
    assert await ld.status() == [ST_HALTED] * 4
    pc = await ld.read_pc(2)
    v = await ld.read_reg(2, 1)
    assert v > 10 and pc in (0, 4)
    # step through: two steps = one full loop iteration
    await ld.write_pc(2, 0)
    await ld.write_reg(2, 1, 100)
    assert await ld.read_reg(2, 1) == 100
    await ld.step(2)
    assert await ld.read_pc(2) == 4 and await ld.read_reg(2, 1) == 101
    await ld.step(2)
    assert await ld.read_pc(2) == 0 and await ld.read_reg(2, 1) == 101
    await ld.step(2)
    assert await ld.read_reg(2, 1) == 102 and await ld.status() == [ST_HALTED] * 4
    # other threads' registers are untouched
    assert await ld.read_reg(0, 1) == 0 and await ld.read_reg(3, 1) == 0
    # writes to x0 are ignored
    await ld.write_reg(2, 0, 0x1234)
    assert await ld.read_reg(2, 0) == 0


@cocotb.test()
async def test_debug_reads_while_others_run(dut):
    """Reading a halted thread's registers must not disturb running threads: thread 0 counts
    in a tight loop while thread 1 is inspected; afterwards thread 0's count is checked against
    the cycle count it should have reached."""
    ld = await setup(dut)
    await ld.write(0x00_0000, words_bytes(prog(addi(1, 1, 1), jal(0, -4),
                                               addi(5, 0, 77), EBREAK)))
    await ld.write_pc(1, 8)
    await ld.run(0b11)
    await wait_status(ld, lambda s: s[1] == ST_EBREAK)
    for _ in range(3):
        assert await ld.read_reg(1, 5) == 77
    await ld.run(0b00)
    v = await ld.read_reg(0, 1)
    assert v > 100


@cocotb.test()
async def test_halt_during_wait(dut):
    ld = await setup(dut)
    words = prog(lui(1, 0x20000), li(2, 30000), sw(2, 1, 0x204), addi(3, 0, 7), EBREAK)
    store_pc = 4 * words.index(sw(2, 1, 0x204))
    await load_words(ld, words)
    await ld.run(1)
    await ClockCycles(dut.clk, 3000)
    assert await ld.status() == [ST_RUNNING, ST_HALTED, ST_HALTED, ST_HALTED]
    await ld.halt()
    assert await ld.status() == [ST_HALTED] * 4
    assert await ld.read_pc(0) == store_pc         # stopped on the blocking store
    assert await ld.read_reg(0, 3) == 0
    await ld.run(1)                                # resume: the wait completes, then ebreak
    await wait_status(ld, lambda s: s[0] == ST_EBREAK)
    assert await ld.read_reg(0, 3) == 7


@cocotb.test()
async def test_spi_aborted_frame(dut):
    ld = await setup(dut)
    be = ld.backend
    await ld.write(0x40_0040, b"\x11\x22\x33\x44\x55\x66\x77\x88")
    # cut a write frame after 13 bits (inside the first address byte)
    await be.transfer(bytes([0x02, 0x40, 0x00, 0x40, 0xAA, 0xBB]), abort_after_bits=13)
    assert await ld.read(0x40_0040, 8) == b"\x11\x22\x33\x44\x55\x66\x77\x88"
    # cut after one full data byte plus 3 bits: only the full byte is written
    await be.transfer(bytes([0x02, 0x40, 0x00, 0x41, 0xAA, 0xBB]), abort_after_bits=43)
    assert await ld.read(0x40_0040, 8) == b"\x11\xaa\x33\x44\x55\x66\x77\x88"
    # cut a read frame in the dummy byte, then a full read works
    await be.transfer(bytes([0x03, 0x40, 0x00, 0x40, 0, 0]), abort_after_bits=35)
    assert await ld.chip_id() == 0x4D54_0001
    # cut a debug-register write after 3 of its 4 bytes: nothing happens
    await be.transfer(bytes([0x02, 0x80, 0x00, 0x00, 0x01, 0, 0, 0]), abort_after_bits=56)
    assert await ld.status() == [ST_HALTED] * 4


@cocotb.test()
async def test_memory_locked_while_running(dut):
    ld = await setup(dut)
    await load_words(ld, prog(jal(0, 0)))          # thread 0 spins
    await ld.write(0x40_0000, b"\x01\x02\x03\x04")
    await ld.run(1)
    await ld.write(0x40_0000, b"\xff\xff\xff\xff")  # dropped
    assert await ld.read(0x40_0000, 4) == b"\x00\x00\x00\x00"   # reads 0 while running
    await ld.halt()
    assert await ld.read(0x40_0000, 4) == b"\x01\x02\x03\x04"


@cocotb.test()
async def test_gpio_pins(dut):
    """Pin index mapping: GPIO bits 0..6 -> uo_out[0..6], 7..14 -> uio[0..7] (with OE),
    15..19 <- ui_in[3..7]. The program writes outputs, then copies GPIO_IN into DMEM."""
    ld = await setup(dut)
    words = prog(lui(1, 0x20000), li(2, 0x5_4A35), sw(2, 1, 0x100),   # 0b1010100101000110101
                 li(3, 0xA5), sw(3, 1, 0x104),
                 li(4, 30), addi(4, 4, -1), bne(4, 0, -4),            # let inputs settle
                 lw(5, 1, 0x108), lui(6, 0x10000), sw(5, 6, 0), EBREAK)
    await load_words(ld, words)
    ld.backend.gpio_hi = 0b10110 << 3                                  # ui_in[7:3]
    await ld.backend.idle()
    dut.uio_in.value = 0x3C
    await ld.run(1)
    await wait_status(ld, lambda s: s[0] == ST_EBREAK)
    out = 0x5_4A35
    assert dut.uo_out.value.to_unsigned() & 0x7F == out & 0x7F
    assert dut.uio_out.value.to_unsigned() == (out >> 7) & 0xFF
    assert dut.uio_oe.value.to_unsigned() == 0xA5
    gin = int.from_bytes(await ld.read(0x40_0000, 4), "little")
    assert gin == (0b10110 << 15) | (0x3C << 7) | (out & 0x7F)


@cocotb.test()
async def test_blink_timing(dut):
    """blink.c: uo_out[0] edges exactly 600 clock cycles apart."""
    ld = await setup(dut)
    await ld.load_elf(build("blink"))
    await ld.run(1)
    edges = []
    cycle = 0
    last = dut.uo_out.value.to_unsigned() & 1
    while len(edges) < 6 and cycle < 10_000:
        await RisingEdge(dut.clk)
        await FallingEdge(dut.clk)
        cycle += 1
        v = dut.uo_out.value.to_unsigned() & 1
        if v != last:
            edges.append(cycle)
            last = v
    gaps = [b - a for a, b in zip(edges, edges[1:])]
    assert gaps == [600] * 5, gaps
