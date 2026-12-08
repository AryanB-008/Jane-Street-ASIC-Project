"""Transports for the SPI load/debug port."""


class SimBackend:
    """cocotb backend: bit-bangs SPI mode 0 on the Tiny Tapeout top (`tb`): ui_in[0] SCK,
    ui_in[1] CS_n, ui_in[2] MOSI, uo_out[7] MISO. `div` = clk cycles per SCK period (>= 4).
    ui_in[7:3] (GPIO inputs) keep the value in `self.gpio_hi` (bits 7:3)."""

    def __init__(self, dut, div=8):
        if div < 4 or div % 2:
            raise ValueError("div must be even and >= 4")
        self.dut = dut
        self.div = div
        self.gpio_hi = 0
        self._sck = self._mosi = 0
        self._cs = 1

    def _drive(self):
        self.dut.ui_in.value = (self.gpio_hi & 0xF8) | (self._mosi << 2) | (self._cs << 1) \
            | self._sck

    async def _wait(self, n):
        from cocotb.triggers import ClockCycles
        await ClockCycles(self.dut.clk, n)

    async def idle(self):
        self._sck, self._cs, self._mosi = 0, 1, 0
        self._drive()

    async def transfer(self, tx: bytes, abort_after_bits=None) -> bytes:
        """One frame. abort_after_bits (tests only) raises CS_n after that many bits."""
        half = self.div // 2
        self._cs, self._sck = 0, 0
        self._drive()
        await self._wait(half)
        rx = bytearray()
        nbits = 0
        for b in tx:
            v = 0
            for i in range(7, -1, -1):
                if abort_after_bits is not None and nbits == abort_after_bits:
                    await self.idle()
                    await self._wait(self.div)
                    return bytes(rx)
                self._mosi = (b >> i) & 1
                self._drive()
                await self._wait(half)
                v = (v << 1) | ((self.dut.uo_out.value.to_unsigned() >> 7) & 1)   # sample
                self._sck = 1
                self._drive()
                await self._wait(half)
                self._sck = 0
                self._drive()
                nbits += 1
            rx.append(v)
        await self._wait(half)
        await self.idle()
        await self._wait(self.div)          # CS_n high time between frames
        return bytes(rx)


class FpgaUartBackend:
    """Boolean Board through the FPGA wrapper's UART->SPI bridge (implemented in Plan 3).
    Framing: host sends [len_hi, len_lo, tx bytes...]; the bridge asserts CS_n for the frame
    and returns exactly len received bytes."""

    def __init__(self, port, baud=1_000_000):
        raise NotImplementedError("FPGA bridge arrives with the FPGA wrapper (Plan 3)")


class Rp2350Backend:
    """Tiny Tapeout demo board (RP2350 drives the SPI pins). Plan 3."""

    def __init__(self, *a, **k):
        raise NotImplementedError("demo-board backend arrives in Plan 3")
