"""The Boolean Board wrapper end to end: programs are loaded through the simulated USB-UART,
the UART->SPI bridge and the chip's SPI port, exactly as `python -m mtload --backend
fpga-uart` does on the board (same FpgaUartBackend code, only the serial port is simulated).
UART at 1 Mbaud with a 60 MHz chip clock, as on the board: 60 clocks per bit."""
import os
import subprocess

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge

from uart_util import REPO, SimUartBackend, UartHost

from mtload import ID_VALUE, Loader  # noqa: E402
from metronome.elf import symbol  # noqa: E402
from metronome.iss import DMEM_BASE  # noqa: E402

DIV = 60
SW = os.path.join(REPO, "sw")
ST_RUNNING, ST_HALTED, ST_EBREAK = 0, 1, 2


def build(name):
    """Build into sw/build/fpga/, not sw/build/: the chip's system tests build the same
    programs in parallel (scripts/run-tests.sh), and two compilers must not write one file."""
    subprocess.run(["make", "-s", "-C", SW, "B=build/fpga", f"build/fpga/{name}.elf"],
                   check=True)
    return os.path.join(SW, "build", "fpga", f"{name}.elf")


def led(dut, i):
    return (dut.led.value.to_unsigned() >> i) & 1


async def press_reset(dut, cycles=20):
    dut.btn_rst.value = 1
    await ClockCycles(dut.clk100, cycles)
    dut.btn_rst.value = 0
    await ClockCycles(dut.clk100, 30)         # 16-cycle reset release + margin


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk100, 16, unit="ns").start())   # ~60 MHz, see tb_fpga.v
    dut.btn_rst.value = 1
    dut.sw.value = 0
    dut.pmod_ja7_i.value = 0
    dut.jc_en.value = 0
    dut.jc_drv.value = 0
    host = UartHost(dut.clk100, dut.uart_rxd, dut.uart_txd, DIV)
    await ClockCycles(dut.clk100, 20)
    assert led(dut, 0) == 1, "MMCM locked LED"
    assert led(dut, 1) == 1, "reset LED while BTN0 is pressed"
    dut.btn_rst.value = 0
    await ClockCycles(dut.clk100, 30)
    assert led(dut, 1) == 0
    # Undefined register contents are 0 on the FPGA but X in simulation: zero them, as the
    # chip's system tests do. (Vivado netlist runs, fpga/sim/netlist-test.sh: the register
    # file is block/LUT RAM whose simulation models start at their INIT value 0, as on the
    # board, and there is no RTL array to write.)
    if os.environ.get("MT_CHIP_NETLIST") != "1":
        rf = dut.dut.u_chip.u_top.u_core.u_rf.g_flops.rf
        for i in range(64):
            rf[i].value = 0
    return host, Loader(SimUartBackend(host))


async def wait_status(ld, pred, tries=50):
    for _ in range(tries):
        s = await ld.status()
        if pred(s):
            return s
    raise TimeoutError(s)


async def edges(dut, n, limit):
    """Clock cycles at which Pmod JA pin 1 (uo_out[0]) changed, until n changes or limit
    cycles."""
    sig, bit, clk = dut.pmod_ja_o, 0, dut.clk100
    out, cyc = [], 0
    last = (sig.value.to_unsigned() >> bit) & 1
    while len(out) < n and cyc < limit:
        await RisingEdge(clk)
        await FallingEdge(clk)
        cyc += 1
        v = (sig.value.to_unsigned() >> bit) & 1
        if v != last:
            out.append(cyc)
            last = v
    return out


@cocotb.test()
async def test_id_and_status_over_uart(dut):
    host, ld = await setup(dut)
    assert await ld.chip_id() == ID_VALUE
    assert await ld.status() == [ST_HALTED] * 4
    assert await ld.running() == 0
    assert host.ferr == 0
    assert led(dut, 3) == 0, "bridge error LED"


@cocotb.test()
async def test_blink_over_uart(dut):
    """blink.c loaded over the UART runs: Pmod JA pin 1 (uo_out[0]) toggles exactly every
    600 cycles; its LED (5) is lit, and the bridge-activity LED (2) lit during frames."""
    host, ld = await setup(dut)
    elf = build("blink")
    act = []

    async def watch_led2():
        while True:
            await RisingEdge(dut.clk100)
            if led(dut, 2):
                act.append(1)
                return
    cocotb.start_soon(watch_led2())
    await ld.load_elf(elf)
    assert act, "UART activity LED never lit"
    await ld.run(1)
    e = await edges(dut, 6, 20_000)
    gaps = [b - a for a, b in zip(e, e[1:])]
    assert gaps == [600] * 5, gaps
    for _ in range(1500):                       # toggling pin: LED 5 steadily on
        await FallingEdge(dut.clk100)
        assert led(dut, 5) == 1, "uo_out[0] activity LED"
    s = await ld.status()
    assert s[0] == ST_RUNNING and s[1:] == [ST_HALTED] * 3
    assert host.ferr == 0 and led(dut, 3) == 0


@cocotb.test()
async def test_smoke_over_uart(dut):
    """smoke.c: runs to EBREAK and its result is read back over the UART."""
    host, ld = await setup(dut)
    elf = build("smoke")
    assert await ld.load_elf(elf) == 0
    await ld.run(1)
    s = await wait_status(ld, lambda s: s[0] != ST_RUNNING)
    assert s[0] == ST_EBREAK
    res = symbol(elf, "result") - DMEM_BASE
    assert await ld.read_word(0x40_0000 + res) == 0x600D


@cocotb.test()
async def test_pins_and_tristates(dut):
    """fpga_pins.c: uo_out[6:0] reach Pmod JA, uio[3:0] drive Pmod JC through the IOBUFs,
    uio[7:4] stay released (the testbench drives them), and GPIO_IN sees JC, JA pin 10
    (ui_in[3]) and SW3..0 (ui_in[7:4])."""
    host, ld = await setup(dut)
    elf = build("fpga_pins")
    dut.jc_en.value = 0xF0
    dut.jc_drv.value = 0x90                     # uio[7:4] = 1001
    dut.pmod_ja7_i.value = 1
    dut.sw.value = 0b0110
    # before the program runs, every uio pin is released: undriven JC pins read the pull-down
    await ClockCycles(dut.clk100, 5)
    assert dut.pmod_jc.value.to_unsigned() == 0x90
    await ld.load_elf(elf)
    await ld.run(1)
    s = await wait_status(ld, lambda s: s[0] != ST_RUNNING)
    assert s[0] == ST_EBREAK
    assert dut.pmod_ja_o.value.to_unsigned() == 0x55
    assert dut.pmod_jc.value.to_unsigned() == 0x9A   # FPGA drives 1010, tb drives 1001
    ins = 0x9 << 11 | 1 << 15 | 0b0110 << 16
    seen1 = await ld.read_word(0x40_0000 + symbol(elf, "seen1") - DMEM_BASE)
    seen2 = await ld.read_word(0x40_0000 + symbol(elf, "seen2") - DMEM_BASE)
    assert seen1 == ins | 0x5 << 7 | 0x2A, hex(seen1)
    assert seen2 == ins | 0xA << 7 | 0x55, hex(seen2)


@cocotb.test()
async def test_reset_button(dut):
    """BTN0 while blink runs: the chip halts, every pin is released and low, and loading
    works again afterwards."""
    host, ld = await setup(dut)
    elf = build("blink")
    await ld.load_elf(elf)
    await ld.run(1)
    assert len(await edges(dut, 2, 2000)) == 2
    await press_reset(dut)
    assert dut.pmod_ja_o.value.to_unsigned() == 0
    assert dut.pmod_jc.value.to_unsigned() == 0
    assert await edges(dut, 1, 1500) == []
    assert led(dut, 5) == 0, "LED 5 off: pin low and quiet for > 2**STRETCH cycles"
    assert await ld.status() == [ST_HALTED] * 4
    assert await ld.read_pc(0) == 0
    await ld.load_elf(elf)
    await ld.run(1)
    e = await edges(dut, 3, 5000)
    assert [b - a for a, b in zip(e, e[1:])] == [600, 600]
