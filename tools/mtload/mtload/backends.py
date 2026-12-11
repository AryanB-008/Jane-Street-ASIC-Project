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
    """Boolean Board through the FPGA wrapper's UART->SPI bridge (fpga/mt_uart_spi_bridge.v).
    Framing: host sends [len_hi, len_lo, tx bytes...]; the bridge asserts CS_n for the frame
    and returns exactly len received bytes.

    `port`: serial device (Linux: the FTDI's second channel, usually /dev/ttyUSB1; Windows:
    COMn). `ser`: any object with pyserial's write()/read()/timeout instead of opening a port
    (tests). pyserial is imported only when a port is opened, so code and tests that never
    open one do not need it.

    On open the backend waits `settle` seconds (longer than the bridge's 50 ms stall timeout)
    and discards anything pending, so a frame left half-sent by an earlier, killed session is
    flushed by the bridge before the first new header arrives."""

    MAX_LEN = 0xFFFF

    def __init__(self, port=None, baud=1_000_000, ser=None, settle=0.1):
        self.baud = baud
        if ser is None:
            if port is None:
                raise ValueError("FpgaUartBackend needs a serial port (or ser=)")
            try:
                import serial
            except ImportError as e:
                raise ImportError("FpgaUartBackend needs pyserial: pip install pyserial") from e
            import time
            ser = serial.Serial(port, baud, timeout=1.0)
            time.sleep(settle)
            ser.reset_input_buffer()
        self.ser = ser

    @classmethod
    def frame(cls, tx: bytes) -> bytes:
        """The bytes sent over the UART for one SPI frame."""
        if len(tx) > cls.MAX_LEN:
            raise ValueError(f"frame of {len(tx)} bytes > {cls.MAX_LEN} (CS_n must span it)")
        return bytes([len(tx) >> 8, len(tx) & 0xFF]) + bytes(tx)

    async def _exchange(self, data: bytes, n: int) -> bytes:
        """Send `data`, return the `n` reply bytes (fewer only on timeout). Blocking: the
        bridge answers within one UART byte time, so this never stalls an event loop long."""
        self.ser.timeout = 0.5 + 20.0 * len(data) / self.baud    # 2x the wire time + margin
        self.ser.write(data)
        return bytes(self.ser.read(n))

    async def idle(self):
        pass

    async def transfer(self, tx: bytes, abort_after_bits=None) -> bytes:
        if abort_after_bits is not None:
            raise NotImplementedError("the UART bridge always sends whole frames")
        tx = bytes(tx)
        if not tx:
            return b""
        rx = await self._exchange(self.frame(tx), len(tx))
        if len(rx) != len(tx):
            raise IOError(f"UART bridge returned {len(rx)} of {len(tx)} bytes "
                          "(board not configured, wrong port/baud, or chip in reset?)")
        return rx

    def close(self):
        self.ser.close()


class Rp2350Backend:
    """Tiny Tapeout demo board (RP2350 drives the SPI pins). Plan 3."""

    def __init__(self, *a, **k):
        raise NotImplementedError("demo-board backend arrives in Plan 3")
