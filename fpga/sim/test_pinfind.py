"""Pmod B pin finder (fpga/pinfind/mt_pinfind.v): every candidate pin sends its own ball name
as UART text, and a jumper from a candidate to the probe pin lights exactly that candidate's
LED. Runs with 16 clocks per UART bit (tb_pinfind.v)."""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge

CAND = ["B15", "A15", "B16", "A16", "B17", "A17", "C17", "B18"]
BIT = 16                    # clocks per UART bit in tb_pinfind.v
FRAME = 50 * BIT            # one "XNN\r\n" frame


async def start(dut, jumper=8):
    cocotb.start_soon(Clock(dut.clk100, 10, unit="ns").start())
    dut.jumper.value = jumper
    dut.foreign.value = 0
    await ClockCycles(dut.clk100, 5)


async def uart_read(dut, k, n):
    """Decode n 8N1 characters from candidate pin k. The stream never idles, so decoding
    starts at a frame boundary (internal bit counter at 0, middle of the bit), then samples
    every bit and checks each start and stop bit."""
    while not (int(dut.dut.bitpos.value) == 0 and int(dut.dut.tick.value) == BIT // 2):
        await RisingEdge(dut.clk100)
    await FallingEdge(dut.clk100)
    out = []
    for _ in range(n):
        bits = []
        for _ in range(10):
            bits.append((int(dut.cand.value) >> k) & 1)
            await ClockCycles(dut.clk100, BIT)
        assert bits[0] == 0, f"start bit {bits}"
        assert bits[9] == 1, f"stop bit {bits}"
        out.append(sum(b << i for i, b in enumerate(bits[1:9])))
    return bytes(out).decode()


@cocotb.test()
async def test_uart_names(dut):
    """Each candidate pin repeats its ball name followed by CR LF at 9600 8N1."""
    await start(dut)
    for k, name in enumerate(CAND):
        text = await uart_read(dut, k, 12)
        assert (name + "\r\n") * 2 in text, f"pin {k}: {text!r}"


@cocotb.test()
async def test_jumper_lights_its_led(dut):
    """Probe wired to candidate k: after a full frame only LED k is lit, LD13 stays off."""
    await start(dut)
    for k in range(8):
        dut.jumper.value = k
        await ClockCycles(dut.clk100, 3 * FRAME)
        v = int(dut.led.value)
        assert v & 0xFF == 1 << k, f"jumper on {CAND[k]}: LEDs {v & 0xFF:08b}"
        assert (v >> 13) & 1 == 0


@cocotb.test()
async def test_open_and_foreign(dut):
    """Nothing on the probe: no LED. A signal that is no candidate: only LD13 ("no match")."""
    await start(dut, jumper=8)
    await ClockCycles(dut.clk100, 3 * FRAME)
    v = int(dut.led.value)
    assert v & 0xFF == 0 and (v >> 13) & 1 == 0

    async def square():
        while True:
            await ClockCycles(dut.clk100, 37)
            dut.foreign.value = 1 - int(dut.foreign.value)
    cocotb.start_soon(square())
    dut.jumper.value = 9
    await ClockCycles(dut.clk100, 3 * FRAME)
    v = int(dut.led.value)
    assert v & 0xFF == 0, f"foreign signal matched {v & 0xFF:08b}"
    assert (v >> 13) & 1 == 1


@cocotb.test()
async def test_heartbeat_bit_is_wired(dut):
    """LD15 is the top bit of a free-running counter (its toggling is too slow to wait for;
    check it is not stuck at X)."""
    await start(dut)
    await RisingEdge(dut.clk100)
    assert dut.led.value.is_resolvable
