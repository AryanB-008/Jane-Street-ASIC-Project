"""UART far-end device model (cocotb).

    dev = UartDevice(dut.clk, rx_from_chip, tx_to_chip, period_cycles=16)
    dev.start()                     # receiver runs in the background
    await dev.send(b"hi")           # drive the chip's RX line
    data = await dev.recv(2)        # bytes the chip sent (waits for them)

Timing (all in rising edges of ``dut_clk``):
- Receiver: idle-high line. A start bit is a high-to-low change seen at any time. The model
  then waits ``period_cycles // 2`` rising edges and samples the start bit there (if it is
  high again the event is dropped as a glitch); every later bit (data LSB first, optional
  parity, stop bits) is sampled exactly ``period_cycles`` rising edges after the previous
  sample. A rising edge samples the value the line held just before that edge, so a chip that
  changes its pin on the rising edge of cycle t0 + i*P is sampled at t0 + i*P + P//2, which
  matches the chip's own receive rule. A stop bit sampled low is a framing error; after one,
  the receiver waits for the line to go high before looking for the next start bit.
- Transmitter: every bit lasts exactly ``period_cycles`` clock cycles; level changes are made
  right after a rising edge. Back-to-back bytes have no extra gap. The line idles high.
- Echo mode: each byte received without error is sent back (queued behind other sends).
"""
import cocotb
from cocotb.queue import Queue
from cocotb.triggers import ClockCycles, Lock, with_timeout

from .pins import pin, wait_change


class UartFrame:
    def __init__(self, data, framing_error=False, parity_error=False):
        self.data, self.framing_error, self.parity_error = data, framing_error, parity_error

    @property
    def ok(self):
        return not (self.framing_error or self.parity_error)

    def __repr__(self):
        flags = ("F" if self.framing_error else "") + ("P" if self.parity_error else "")
        return f"UartFrame(0x{self.data:02x}{' ' + flags if flags else ''})"


def parity_bit(value, bits, parity):
    ones = bin(value & ((1 << bits) - 1)).count("1")
    return ones & 1 if parity == "even" else (ones & 1) ^ 1


class UartDevice:
    def __init__(self, dut_clk, rx_from_chip, tx_to_chip, period_cycles, bits=8, parity=None,
                 stop_bits=1, echo=False):
        assert period_cycles >= 2, "need at least 2 cycles per bit"
        assert parity in (None, "even", "odd")
        assert 5 <= bits <= 9 and stop_bits in (1, 2)
        self.clk = dut_clk
        self.rx = pin(rx_from_chip)
        self.tx = pin(tx_to_chip) if tx_to_chip is not None else None
        self.period = period_cycles
        self.bits, self.parity, self.stop_bits, self.echo = bits, parity, stop_bits, echo
        self.frames = []           # every UartFrame received, in order
        self.glitches = 0          # start edges that were high again at mid-bit
        self._q = Queue()
        self._lock = Lock()
        self._task = None
        if self.tx is not None:
            self.tx.write(1)

    # ---- receiver ----------------------------------------------------------------------
    def start(self):
        if self._task is None:
            self._task = cocotb.start_soon(self._receiver())
        return self

    def stop(self):
        if self._task is not None:
            self._task.cancel()
            self._task = None

    @property
    def received(self):
        """Data of every frame received so far (including errored ones)."""
        return bytes(f.data & 0xFF for f in self.frames)

    @property
    def errors(self):
        return [f for f in self.frames if not f.ok]

    async def recv_frame(self, timeout_ns=None):
        if timeout_ns is None:
            return await self._q.get()
        return await with_timeout(self._q.get(), timeout_ns, "ns")

    async def recv(self, n, timeout_ns=None):
        """Wait for n more frames and return their data as bytes."""
        out = []
        for _ in range(n):
            out.append((await self.recv_frame(timeout_ns)).data & 0xFF)
        return bytes(out)

    async def _wait_level(self, level):
        while self.rx.read() != level:
            await wait_change(self.rx)

    async def _receiver(self):
        P = self.period
        await self._wait_level(1)
        while True:
            await self._wait_level(0)            # start edge (high -> low)
            await ClockCycles(self.clk, P // 2)
            if self.rx.read() != 0:
                self.glitches += 1
                await self._wait_level(1)
                continue
            value = 0
            for i in range(self.bits):
                await ClockCycles(self.clk, P)
                value |= (self.rx.read() or 0) << i
            perr = False
            if self.parity:
                await ClockCycles(self.clk, P)
                perr = (self.rx.read() or 0) != parity_bit(value, self.bits, self.parity)
            ferr = False
            for _ in range(self.stop_bits):
                await ClockCycles(self.clk, P)
                if self.rx.read() != 1:
                    ferr = True
            frame = UartFrame(value, framing_error=ferr, parity_error=perr)
            self.frames.append(frame)
            self._q.put_nowait(frame)
            if self.echo and frame.ok and self.tx is not None:
                cocotb.start_soon(self.send([value]))
            if ferr:
                await self._wait_level(1)

    # ---- transmitter -------------------------------------------------------------------
    async def send(self, data, period_cycles=None, stop_bits=None, bad_stop=False):
        """Drive each value of ``data`` (bytes or ints) onto the chip's RX line.
        ``period_cycles`` overrides the bit period for this call (baud-mismatch tests);
        ``bad_stop`` sends the stop bit low (framing-error tests)."""
        P = period_cycles or self.period
        nstop = stop_bits or self.stop_bits
        async with self._lock:
            await ClockCycles(self.clk, 1)       # align level changes to a rising edge
            for v in data:
                bits = [0] + [(v >> i) & 1 for i in range(self.bits)]
                if self.parity:
                    bits.append(parity_bit(v, self.bits, self.parity))
                bits += [0 if bad_stop else 1] * nstop
                for b in bits:
                    self.tx.write(b)
                    await ClockCycles(self.clk, P)
            self.tx.write(1)
