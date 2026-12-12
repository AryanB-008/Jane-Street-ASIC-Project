"""Transports for the SPI load/debug port."""
import os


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


class DemoBoardBackend:
    """Tiny Tapeout demo board: the RP2350 runs tools/mtload/rp2350/mtload_fw.py under TT's
    MicroPython SDK and bit-bangs the SPI pins. Over the board's USB serial port (Linux:
    /dev/ttyACM0) the framing is the FPGA bridge's: [len_hi, len_lo, tx bytes...] -> len
    MISO bytes. Same interface as FpgaUartBackend (transfer/idle/close), plus capture() and
    reset_chip().

    On open (start=True) the backend takes over the MicroPython REPL (Ctrl-C, raw REPL
    Ctrl-A), sends the firmware source (upload=True; or `import mtload_fw` if it was copied to
    the board's flash with upload=False), calls serve(project, clock_hz) and waits for the
    firmware's banner; the board's setup messages before it are skipped. close() tells the
    firmware to exit and puts the REPL back (Ctrl-B). start=False: the firmware is already
    serving. `ser`: any pyserial-like object (tests). pyserial is imported only to open a port.
    VERIFY (hardware): the raw-REPL handshake against the installed MicroPython."""

    MAX_LEN = 0xFFFF
    DEFAULT_PORT = "/dev/ttyACM0"
    BANNER = b"MTLOAD-FW 1\n"
    PROJECT = "tt_um_metronome_protocol_emu"
    FW_PATH = os.path.join(os.path.dirname(__file__), "..", "rp2350", "mtload_fw.py")

    def __init__(self, port=None, ser=None, start=True, upload=True, project=PROJECT,
                 clock_hz=60_000_000, settle=0.25, start_timeout=15.0):
        if clock_hz > 60_000_000:
            raise ValueError("the chip is specified for at most 60 MHz")
        self.clock_hz = clock_hz
        if ser is None:
            try:
                import serial
            except ImportError as e:
                raise ImportError("DemoBoardBackend needs pyserial: pip install pyserial") from e
            import time
            ser = serial.Serial(port or self.DEFAULT_PORT, 115200, timeout=1.0)
            time.sleep(settle)          # > the firmware's 100 ms stall timeout
            ser.reset_input_buffer()
        self.ser = ser
        self.started = False
        if start:
            self._start(upload, project, clock_hz, start_timeout)

    # ---- REPL handshake ------------------------------------------------------------------
    def _read_until(self, marker, timeout):
        import time
        self.ser.timeout = 0.05
        buf = bytearray()
        t_end = time.monotonic() + timeout
        while marker not in buf:
            if time.monotonic() > t_end:
                raise IOError(f"demo board: no {marker!r} within {timeout} s; got {bytes(buf)[-300:]!r}")
            buf += self.ser.read(1)
        return bytes(buf)

    def _start(self, upload, project, clock_hz, timeout):
        import time
        self.ser.write(b"\x00\x00\x00")      # a firmware left serving from before: exit
        time.sleep(0.05)
        self.ser.write(b"\r\x03\x03")         # stop whatever runs (e.g. the SDK's main.py)
        time.sleep(0.1)
        self.ser.reset_input_buffer()
        self.ser.write(b"\x01")               # raw REPL
        self._read_until(b"raw REPL; CTRL-B to exit\r\n>", 3.0)
        if upload:
            with open(self.FW_PATH, "rb") as f:
                code = f.read()
            code += b"\nserve(%s, %d)\n" % (repr(project).encode(), clock_hz)
        else:
            code = b"import mtload_fw\nmtload_fw.serve(%s, %d)\n" % (repr(project).encode(),
                                                                     clock_hz)
        for i in range(0, len(code), 256):    # USB CDC flow control paces this
            self.ser.write(code[i:i + 256])
        self.ser.write(b"\x04")
        self._read_until(b"OK", 3.0)
        try:
            self._read_until(self.BANNER, timeout)
        except IOError as e:
            raise RuntimeError(f"demo board firmware did not start (project on this chip? "
                               f"wrong SDK?): {e}") from None
        self.started = True

    # ---- frames --------------------------------------------------------------------------
    frame = classmethod(FpgaUartBackend.frame.__func__)

    async def idle(self):
        pass

    def _timeout(self, n):
        return 1.0 + n * 8 * 100e-6           # bit-bang is slow: allow 100 us per bit

    async def transfer(self, tx: bytes, abort_after_bits=None) -> bytes:
        if abort_after_bits is not None:
            raise NotImplementedError("the demo board firmware always sends whole frames")
        tx = bytes(tx)
        if not tx:
            return b""
        self.ser.timeout = self._timeout(len(tx))
        self.ser.write(self.frame(tx))
        rx = bytes(self.ser.read(len(tx)))
        if len(rx) != len(tx):
            raise IOError(f"demo board returned {len(rx)} of {len(tx)} bytes "
                          "(firmware not running, wrong port, or project not selected?)")
        return rx

    def capture(self, n: int):
        """n samples of uo_out[7:0] taken by the RP2350 back to back. Returns (samples,
        elapsed_us); the sample rate is n / elapsed_us MHz (MicroPython speed, ~100s of kHz)."""
        if not 0 < n <= 0xFFFF:
            raise ValueError("1..65535 samples")
        self.ser.timeout = 2.0 + n * 50e-6
        self.ser.write(bytes([0, 0, 1, n >> 8, n & 0xFF]))
        rx = bytes(self.ser.read(n + 4))
        if len(rx) != n + 4:
            raise IOError(f"capture: got {len(rx)} of {n + 4} bytes")
        return rx[:n], int.from_bytes(rx[n:], "little")

    def reset_chip(self):
        """Pulse the project's rst_n (the chip comes back with every thread halted)."""
        self.ser.write(b"\x00\x00\x02")
        self._read_until(b"RST\n", 3.0)

    def close(self):
        if self.started:
            self.ser.write(b"\x00\x00\x00")   # firmware exits to the raw REPL
            try:
                self._read_until(b"\x04>", 2.0)   # raw REPL: end of the exec'd code
            except IOError:
                pass
            self.ser.write(b"\x02")           # back to the normal REPL
            self.started = False
        self.ser.close()


Rp2350Backend = DemoBoardBackend              # the old Plan-3 placeholder name
