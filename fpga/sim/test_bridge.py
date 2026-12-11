"""UART->SPI bridge alone (tb_bridge: 60 MHz, 6 Mbaud so UART bytes are 100 cycles, HALF=4,
TIMEOUT=3000 cycles). An SPI target model answers each byte with (previous byte ^ 0xA5)
(0x5A for the first byte of a frame), changing MISO right after rising SCK like the chip.
The model also checks the SPI timing rules the chip relies on."""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge

from uart_util import SimUartBackend, UartHost

DIV = 10          # 60 MHz / 6 Mbaud
HALF = 4


class SpiTarget:
    def __init__(self, dut):
        self.dut = dut
        self.frames = []          # MOSI bytes of each completed frame
        self.cs_pulses = 0
        self.errors = []
        dut.spi_miso.value = 0
        cocotb.start_soon(self._run())

    def _err(self, msg):
        self.errors.append(msg)

    async def _run(self):
        d = self.dut
        prev_sck, prev_cs, prev_mosi = 0, 1, 0
        cur, out = [], 0x5A
        bits = val = 0
        sck_hi = sck_lo = 0       # length of the current SCK level, in cycles
        since_cs_fall = 0
        while True:
            await RisingEdge(d.clk)
            sck, cs, mosi = int(d.spi_sck.value), int(d.spi_cs_n.value), int(d.spi_mosi.value)
            if prev_cs and not cs:                       # frame start
                cur, out, bits, val, since_cs_fall = [], 0x5A, 0, 0, 0
                d.spi_miso.value = out >> 7 & 1
                self.cs_pulses += 1
                if sck:
                    self._err("SCK high at CS_n fall")
            elif not prev_cs and cs:                     # frame end
                if bits:
                    self._err(f"CS_n rose mid-byte ({bits} bits)")
                if sck:
                    self._err("SCK high at CS_n rise")
                self.frames.append(bytes(cur))
            if not cs:
                since_cs_fall += 1
                if sck and not prev_sck:                 # rising: sample MOSI
                    if since_cs_fall < HALF:
                        self._err("first SCK rise too soon after CS_n")
                    if sck_lo < HALF:
                        self._err(f"SCK low for {sck_lo} < {HALF} cycles")
                    if mosi != prev_mosi:
                        self._err("MOSI changed on the SCK rising edge")
                    val = val << 1 | mosi
                    bits += 1
                    if bits == 8:
                        cur.append(val)
                        out = val ^ 0xA5
                        bits = val = 0
                    d.spi_miso.value = (out >> (7 - bits)) & 1
                if not sck and prev_sck and sck_hi < HALF:
                    self._err(f"SCK high for {sck_hi} < {HALF} cycles")
            if sck != prev_sck:
                sck_hi = sck_lo = 0
            if sck:
                sck_hi += 1
            else:
                sck_lo += 1
            prev_sck, prev_cs, prev_mosi = sck, cs, mosi


def expected_reply(tx):
    out, prev = [], None
    for b in tx:
        out.append(0x5A if prev is None else prev ^ 0xA5)
        prev = b
    return bytes(out)


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    host = UartHost(dut.clk, dut.uart_rx, dut.uart_tx, DIV)
    dut.spi_miso.value = 0
    dut.rst.value = 1
    await ClockCycles(dut.clk, 5)
    dut.rst.value = 0
    spi = SpiTarget(dut)
    await ClockCycles(dut.clk, 5)
    return host, spi, SimUartBackend(host)


@cocotb.test()
async def test_frames_random(dut):
    """Random frame lengths 1..300 and contents: exactly len bytes back, the right ones, one
    CS_n pulse per frame, and every SPI timing rule held."""
    host, spi, be = await setup(dut)
    rng = random.Random(3)
    sent = []
    for n in [1, 2, 5, 33, 300] + [rng.randint(1, 40) for _ in range(10)]:
        tx = bytes(rng.getrandbits(8) for _ in range(n))
        rx = await be.transfer(tx)
        assert rx == expected_reply(tx), (n, rx.hex(), expected_reply(tx).hex())
        sent.append(tx)
    await ClockCycles(dut.clk, 50)
    assert spi.frames == sent
    assert spi.cs_pulses == len(sent)
    assert spi.errors == []
    assert host.ferr == 0
    assert dut.err.value == 0


@cocotb.test()
async def test_zero_length_frame(dut):
    """len = 0: no CS_n pulse, nothing back, and the next frame still works."""
    host, spi, be = await setup(dut)
    await host.send(b"\x00\x00")
    await ClockCycles(dut.clk, 30 * DIV)
    assert spi.cs_pulses == 0 and len(host.rx) == 0
    assert await be.transfer(b"\x12\x34") == expected_reply(b"\x12\x34")
    assert dut.err.value == 0


@cocotb.test()
async def test_back_to_back_frames(dut):
    """Two frames sent as one burst (no gap between them on the UART): both answered."""
    host, spi, be = await setup(dut)
    a, b = bytes(range(10)), bytes(range(100, 117))
    cocotb.start_soon(host.send(be.frame(a) + be.frame(b)))
    rx = await host.recv(len(a) + len(b), 100 * 10 * DIV)
    assert rx == expected_reply(a) + expected_reply(b)
    await ClockCycles(dut.clk, 50)
    assert spi.frames == [a, b] and spi.errors == []


@cocotb.test()
async def test_stalled_frame_recovers(dut):
    """A frame that stops halfway (host killed) is ended after TIMEOUT, `err` is set, and the
    next full frame works."""
    host, spi, be = await setup(dut)
    await host.send(b"\x00\x08\x01\x02\x03")             # announces 8, sends 3
    await ClockCycles(dut.clk, 3000 + 40 * DIV)
    assert dut.spi_cs_n.value == 1 and dut.active.value == 0
    assert dut.err.value == 1
    host.rx.clear()
    assert await be.transfer(b"\x77\x66") == expected_reply(b"\x77\x66")
    # a header cut after its first byte also times out
    await host.send(b"\x00")
    await ClockCycles(dut.clk, 3000 + 40 * DIV)
    assert dut.active.value == 0
    assert await be.transfer(b"\x01") == expected_reply(b"\x01")
    assert spi.errors == []


@cocotb.test()
async def test_framing_error_flagged(dut):
    """A byte with a low stop bit is dropped and sets `err`."""
    host, spi, be = await setup(dut)
    for bit in [0] + [1] * 8 + [0]:                       # 0xFF with a bad stop bit
        dut.uart_rx.value = bit
        await ClockCycles(dut.clk, DIV)
    dut.uart_rx.value = 1
    await ClockCycles(dut.clk, 3 * DIV)
    assert dut.err.value == 1 and dut.active.value == 0
