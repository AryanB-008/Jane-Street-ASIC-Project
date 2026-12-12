"""UART and SPI on the full chip (Plan 2, Tasks 4-5).

Each test loads a C example (sw/examples) over the SPI load port, starts it, and connects a
far-end device model (test/models) to the chip's pads. Two independent oracles check the
wire: the device model's own view, and sigrok's protocol decoders on a recording of the pads
(test/sigrok_decode.py). The C program's own results are read back from DMEM at the end.

Pins: UART TX uo_out[0], RX uio[0] (or ui_in[3]); SPI SCK uo_out[1], MOSI uo_out[2],
CS# uo_out[3], MISO uio[1]. Run with WAVES=0 (see scripts/run-tests.sh)."""
import os
import random
import subprocess

import cocotb
from cocotb.triggers import ClockCycles, First, SimTimeoutError, Timer
from cocotb.utils import get_sim_time

from system_util import HERE, setup, wait_status
from models.pins import Pin
from models.spi_flash import SpiFlash
from models.uart import UartDevice
from sigrok_decode import PinRecorder, decode_spi, decode_uart, sigrok_available

from metronome.elf import symbol  # noqa: E402
from metronome.iss import DMEM_BASE  # noqa: E402

SW = os.path.abspath(os.path.join(HERE, "..", "sw"))
VCD_DIR = os.path.join(HERE, "sim_build", "protocols_vcd")
CLK_NS = 10
ST_EBREAK = 2
DMEM_SPI = 0x40_0000
SEED = int(os.environ.get("PROTO_SEED", "1"))

assert sigrok_available(("uart", "spi")), "sigrok-cli with uart/spi decoders is required"


def build(name):
    subprocess.run(["make", "-s", "-C", SW, f"build/{name}.elf"], check=True)
    return os.path.join(SW, "build", f"{name}.elf")


class Program:
    """A C example loaded on the chip; DMEM variables by name."""

    def __init__(self, ld, name):
        self.ld, self.elf = ld, build(name)

    async def load(self):
        await self.ld.load_elf(self.elf)

    def addr(self, var):
        return DMEM_SPI + symbol(self.elf, var) - DMEM_BASE

    async def set(self, var, value, index=0):
        await self.ld.write_word(self.addr(var) + 4 * index, value)

    async def set_bytes(self, var, data):
        await self.ld.write(self.addr(var), bytes(data))

    async def get(self, var, index=0):
        return await self.ld.read_word(self.addr(var) + 4 * index)

    async def get_bytes(self, var, n):
        return await self.ld.read(self.addr(var), n)


def cycle_now():
    return int(get_sim_time("ns")) // CLK_NS


class PadRecorder:
    """Records named pad bits into a sigrok PinRecorder on every change (cheap: no per-cycle
    callback). signals: {name: Pin}."""

    def __init__(self, signals):
        self.signals = signals
        self.rec = PinRecorder(clock_period_ns=CLK_NS)
        self._task = None

    def _sample(self):
        self.rec.record(cycle_now(), {n: (p.raw() if p.raw() in "01" else "x")
                                      for n, p in self.signals.items()})

    async def _run(self):
        handles = {}
        for p in self.signals.values():
            handles[id(p.handle)] = p.handle
        trig = [h.value_change for h in handles.values()]
        while True:
            self._sample()
            await (First(*trig) if len(trig) > 1 else trig[0])
            await Timer(1, "ps")          # let every write of this time step land

    def start(self):
        self._task = cocotb.start_soon(self._run())
        return self

    def stop(self, name):
        self._sample()
        if self._task:
            self._task.cancel()
        os.makedirs(VCD_DIR, exist_ok=True)
        path = os.path.join(VCD_DIR, f"{name}.vcd")
        self.rec.write_vcd(path, end_cycle=cycle_now() + 1)
        return path


class GpioHiPin(Pin):
    """ui_in[3..7] as a model pin. The SPI load port's backend writes the whole ui_in vector
    (it keeps ui_in[7:3] in `gpio_hi`), so a model must drive those bits through it."""

    def __init__(self, dut, backend, bit):
        super().__init__((dut.ui_in, bit))
        self.be = backend

    def write(self, v):
        b = 1 << self.bit
        self.be.gpio_hi = (self.be.gpio_hi | b) if int(v) else (self.be.gpio_hi & ~b)
        self.be._drive()


# ------------------------------------------------------------------------------- UART

def uart_bits(fmt):
    bits, par, stop = fmt
    return 1 + bits + (1 if par else 0) + stop


PARITY = {0: None, 1: "even", 2: "odd"}
SIGROK_PARITY = {0: "none", 1: "even", 2: "odd"}


async def run_uart_hello(dut, P, fmt=(8, 0, 1), text=None, rng=None):
    rng = rng or random.Random(P)
    bits, par, stop = fmt
    if text is None:
        text = bytes(rng.randrange(1, 1 << min(bits, 8)) for _ in range(24))
    ld = await setup(dut, div=4)
    prog = Program(ld, "uart_hello")
    await prog.load()
    for k, v in (("period", P), ("data_bits", bits), ("parity", par), ("stop_bits", stop)):
        await prog.set(k, v)
    await prog.set_bytes("text", text + b"\0")
    dev = UartDevice(dut.clk, (dut.uo_out, 0), None, P, bits=bits, parity=PARITY[par],
                     stop_bits=stop).start()
    rec = PadRecorder({"tx": Pin((dut.uo_out, 0))}).start()
    await ld.run(1)
    frame = uart_bits(fmt) * P
    try:
        got = await dev.recv(len(text), timeout_ns=CLK_NS * (frame * len(text) * 3 + 20000))
    except SimTimeoutError:
        raise AssertionError(f"P={P}: model got only {dev.frames}, glitches {dev.glitches}")
    await ClockCycles(dut.clk, 2 * P)
    vcd = rec.stop(f"uart_hello_P{P}_{bits}{par}{stop}")
    s = await wait_status(ld, lambda s: s[0] == ST_EBREAK)
    assert s[0] == ST_EBREAK
    assert await prog.get("done") == 1 and await prog.get("sent") == len(text)
    # oracle 1: the device model
    assert got == bytes(text), (got, text)
    assert not dev.errors and dev.glitches == 0
    # oracle 2: sigrok
    dec = decode_uart(vcd, tx="tx", bit_cycles=P, data_bits=bits, parity=SIGROK_PARITY[par],
                      stop_bits=stop)["tx"]
    assert [b.value for b in dec] == list(text)
    starts = [b.start for b in dec]
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    if frame >= (320 if par else 200):    # below that the C loop, not the port, sets the pace
        assert all(abs(g - frame) <= 1 for g in gaps), gaps
    return dec


@cocotb.test()
async def test_uart_hello_text(dut):
    """The default string at a random high rate, and back-to-back bytes."""
    P = random.Random(SEED).randrange(20, 65)
    dec = await run_uart_hello(dut, P, text=b"Hello from Metronome!\r\n")
    assert bytes(b.value for b in dec) == b"Hello from Metronome!\r\n"


@cocotb.test()
@cocotb.parametrize(cfg=[(16, (8, 0, 1)), (37, (8, 0, 1)), (64, (8, 0, 1)), (23, (7, 1, 1)),
                         (30, (8, 2, 2)), (41, (5, 0, 1)), (29, (8, 1, 1))])
async def test_uart_hello_random(dut, cfg):
    P, fmt = cfg
    await run_uart_hello(dut, P, fmt, rng=random.Random(SEED * 1000 + P))


@cocotb.test()
async def test_uart_tx_extreme_periods(dut):
    """P = 2 and P = 3 (the fastest the port can do; the model and sigrok still decode at
    2-3 samples per bit because the pads are recorded exactly per cycle)."""
    for P in (3, 2):
        await run_uart_hello(dut, P, text=b"\x55\xaa\x01\xffMT")   # (no 0: C string)


@cocotb.test()
async def test_uart_tx_slowest(dut):
    """P = 65535 (the slowest): one byte, 655k cycles (about a minute)."""
    await run_uart_hello(dut, 65535, text=b"\xa5")


async def run_uart_echo(dut, P, data, rx_thread=1, gap_bits=0, fmt=(8, 0, 1), on_ui=False,
                        timeout_bits=0):
    bits, par, stop = fmt
    ld = await setup(dut, div=4)
    prog = Program(ld, "uart_echo")
    await prog.load()
    rx_pin = 15 if on_ui else 7               # ui_in[3] or uio[0]
    for k, v in (("period", P), ("rx_pin", rx_pin), ("rx_thread", rx_thread),
                 ("timeout_bits", timeout_bits),
                 ("data_bits", bits), ("parity", par), ("stop_bits", stop)):
        await prog.set(k, v)
    rx = GpioHiPin(dut, ld.backend, 3) if on_ui else Pin((dut.uio_in, 0))
    dev = UartDevice(dut.clk, (dut.uo_out, 0), rx, P, bits=bits, parity=PARITY[par],
                     stop_bits=stop).start()
    rec = PadRecorder({"tx": Pin((dut.uo_out, 0)), "rx": Pin(rx)}).start()
    await ld.run(1)
    await ClockCycles(dut.clk, 3000)         # start-up: configure ports, start thread 1
    frame = uart_bits(fmt) * P
    if gap_bits:
        for v in data:
            await dev.send([v])
            await ClockCycles(dut.clk, gap_bits * P)
    else:
        await dev.send(data)
    got = await dev.recv(len(data), timeout_ns=CLK_NS * (frame * 4 + 20000))
    await ClockCycles(dut.clk, 2 * frame)
    vcd = rec.stop(f"uart_echo_P{P}_t{rx_thread}_g{gap_bits}_{bits}{par}{stop}"
                   f"{'_ui' if on_ui else ''}")
    await ld.halt()
    n = len(data)
    # the device model received the echo
    assert got == bytes(data), (got, bytes(data))
    assert not dev.errors
    # the C program's view
    assert await prog.get("received") == n
    assert [await prog.get("errors", i) for i in range(5)] == [0] * 5
    assert await prog.get("overruns") == 0
    assert await prog.get_bytes("rxbuf", n) == bytes(data)
    # sigrok on both lines: what the model sent, and what the chip sent back
    dec = decode_uart(vcd, rx="rx", tx="tx", bit_cycles=P, data_bits=bits,
                      parity=SIGROK_PARITY[par], stop_bits=stop)
    assert [b.value for b in dec["rx"]] == list(data)
    assert [b.value for b in dec["tx"]] == list(data)
    # each echo leaves after its byte arrived
    for r, t in zip(dec["rx"], dec["tx"]):
        assert t.start > r.start + (uart_bits(fmt) - 1.5) * P
    return prog


@cocotb.test()
@cocotb.parametrize(P=[53, 56, 64])
async def test_uart_echo_back_to_back(dut, P):
    """The device sends 32 random bytes with no gaps; thread 1 receives, main echoes."""
    rng = random.Random(SEED * 7 + P)
    await run_uart_echo(dut, P, bytes(rng.randrange(256) for _ in range(32)))


@cocotb.test()
async def test_uart_echo_in_thread(dut):
    """Receiving in the caller's own thread (no receive thread): bytes need gaps at P=40."""
    rng = random.Random(SEED * 11)
    await run_uart_echo(dut, 40, bytes(rng.randrange(256) for _ in range(12)), rx_thread=0,
                        gap_bits=12)


@cocotb.test()
@cocotb.parametrize(P=[34, 40])
async def test_uart_echo_in_thread_back_to_back(dut, P):
    """Plan 3 Task 1: start on event lets the caller's own thread receive back to back (no
    receive thread, no gaps) down to P = 34 (before: P >= ~256)."""
    rng = random.Random(SEED * 23 + P)
    await run_uart_echo(dut, P, bytes(rng.randrange(256) for _ in range(24)), rx_thread=0)


@cocotb.test()
async def test_uart_echo_in_thread_timeout_back_to_back(dut):
    """uart_getc_timeout() in the caller's thread (STATUS[10] re-arm) with no gaps."""
    rng = random.Random(SEED * 29)
    prog = await run_uart_echo(dut, 48, bytes(rng.randrange(256) for _ in range(16)),
                               rx_thread=0, timeout_bits=30)
    assert await prog.get("timeouts") >= 1      # the idle start-up time out


@cocotb.test()
async def test_uart_echo_formats(dut):
    rng = random.Random(SEED * 13)
    for fmt in [(7, 1, 1), (8, 2, 2), (9, 1, 1)]:
        data = [rng.randrange(1 << fmt[0]) for _ in range(8)]
        if fmt[0] == 9:
            data = [d & 0xFF for d in data]  # the C buffer and the checks hold 8 bits
        await run_uart_echo(dut, 56, bytes(data), fmt=fmt)


@cocotb.test()
async def test_uart_echo_rx_on_ui_in(dut):
    """RX on an input-only pin (ui_in[3]) through the 2-flop synchronizer."""
    rng = random.Random(SEED * 17)
    await run_uart_echo(dut, 64, bytes(rng.randrange(256) for _ in range(16)), on_ui=True)


@cocotb.test()
async def test_uart_echo_timeout(dut):
    """uart_getc_timeout(): bytes with gaps longer than the timeout still come through, and
    the timeouts are counted."""
    rng = random.Random(SEED * 19)
    data = bytes(rng.randrange(256) for _ in range(6))
    prog = await run_uart_echo(dut, 56, data, gap_bits=50, timeout_bits=20)
    assert await prog.get("timeouts") >= len(data)


@cocotb.test()
async def test_uart_rx_framing_and_baud_errors(dut):
    """A low stop bit counts as a framing error and is not echoed; a sender 4% fast is still
    read correctly; the receiver keeps working afterwards."""
    P = 64
    ld = await setup(dut, div=4)
    prog = Program(ld, "uart_echo")
    await prog.load()
    await prog.set("period", P)
    dev = UartDevice(dut.clk, (dut.uo_out, 0), (dut.uio_in, 0), P).start()
    await ld.run(1)
    await ClockCycles(dut.clk, 3000)
    await dev.send(b"\x11")
    await dev.send(b"\x22", bad_stop=True)
    await ClockCycles(dut.clk, 30 * P)
    await dev.send(b"\x33\x44\x55", period_cycles=P - P // 25)
    await ClockCycles(dut.clk, 30 * P)
    await dev.send(b"\x66")
    got = await dev.recv(5, timeout_ns=CLK_NS * 100 * P)
    await ld.halt()
    assert got == b"\x11\x33\x44\x55\x66"
    assert await prog.get("received") == 5
    assert await prog.get("errors", 2) == 1


# ------------------------------------------------------------------------------- SPI

class RecordingFlash(SpiFlash):
    """SpiFlash that also keeps every transaction as the model saw it: (MOSI bytes, MISO
    bytes), MISO idle = 1, so a released byte reads 0xFF."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.transactions = []

    def _finish(self, nbits):
        rx = bytes(self._rx)
        tx = bytes(0xFF if self._out.get(i) is None else self._out[i] for i in range(len(rx)))
        if rx:
            self.transactions.append((rx, tx))
        super()._finish(nbits)


async def run_spi_flash(dut, mode, P, cs_by_port, rng):
    ld = await setup(dut, div=4)
    prog = Program(ld, "spi_flash")
    await prog.load()
    n = rng.randrange(4, 33)
    data = bytes(rng.randrange(256) for _ in range(n))
    addr = rng.randrange(16) * 256 + rng.randrange(0, 257 - n)   # inside one page
    for k, v in (("mode", mode), ("period", P), ("cs_by_port", cs_by_port), ("addr", addr),
                 ("len", n)):
        await prog.set(k, v)
    await prog.set_bytes("data", data)
    flash = RecordingFlash((dut.uo_out, 1), (dut.uo_out, 3), (dut.uo_out, 2), (dut.uio_in, 1),
                           mode=mode, program_ns=CLK_NS * 1500, miso_idle=1)
    # ignore the start-up period: CS# is 0 until the program sets it high
    sig = {"sck": Pin((dut.uo_out, 1)), "mosi": Pin((dut.uo_out, 2)),
           "cs": Pin((dut.uo_out, 3)), "miso": Pin((dut.uio_in, 1))}
    await ld.run(1)
    while Pin((dut.uo_out, 3)).read() != 1:
        await ClockCycles(dut.clk, 1)
    flash.start()
    rec = PadRecorder(sig).start()
    s = await wait_status(ld, lambda s: s[0] == ST_EBREAK, timeout_frames=5000)
    vcd = rec.stop(f"spi_flash_m{mode}_P{P}_cs{cs_by_port}")
    assert s[0] == ST_EBREAK
    # the C program's results
    assert await prog.get("done") == 0x600D
    assert await prog.get_bytes("jedec", 3) == bytes([0x4D, 0x40, 0x0C])
    assert await prog.get("sr_after_wren") == 0x02
    assert await prog.get("sr_first_poll") & 1
    assert await prog.get("polls") > 1 and await prog.get("sr_final") == 0
    assert await prog.get_bytes("readback", n) == data
    assert await prog.get("match") == 1
    # the flash model's view
    assert flash.errors == [], flash.errors
    page = addr & ~0xFF
    assert bytes(flash.mem[page | ((addr + j) & 0xFF)] for j in range(n)) == data
    cmds = [t[0][0] for t in flash.transactions]
    assert cmds == [0x9F, 0x06, 0x05, 0x02, 0x05, 0x03], [hex(c) for c in cmds]
    # sigrok: every frame's MOSI and MISO bytes equal what the model saw
    frames = decode_spi(vcd, clk="sck", mosi="mosi", miso="miso", cs="cs", mode=mode)
    frames = [f for f in frames if f]     # sigrok reports an empty frame at trace start
    assert len(frames) == len(flash.transactions)
    for f, (mo, mi) in zip(frames, flash.transactions):
        assert bytes(w.mosi for w in f) == mo
        assert bytes(w.miso for w in f) == mi
    # back-to-back bytes inside one spi_transfer() call (the READ data; the 4 command and
    # address bytes are a separate call): word starts exactly 8 bit periods apart
    read = frames[-1][4:]
    gaps = {b.start - a.start for a, b in zip(read, read[1:])}
    assert gaps == {8 * P}, gaps
    if cs_by_port:
        check_cs_timing(rec.rec, mode, P)
    return flash


def check_cs_timing(rec, mode, P):
    """CS# by port OUT_AT: in every frame the first SCK edge comes exactly P (CPHA=1) or
    P + P/2 (CPHA=0) cycles after CS# falls (START_AT = CS# time + P)."""
    cs = rec.changes("cs")
    sck = rec.changes("sck")
    falls = [c for c, v in cs if v == "0"]
    assert falls
    lead = P if mode & 1 else P + P // 2
    for f in falls:
        first = min(c for c, _ in sck if c > f)
        assert first - f == lead, (f, first, lead)


@cocotb.test()
@cocotb.parametrize(mode=[0, 1, 2, 3], cs_by_port=[0, 1])
async def test_spi_flash(dut, mode, cs_by_port):
    rng = random.Random(SEED * 100 + mode * 2 + cs_by_port)
    P = rng.choice([8, 10, 12, 16])
    await run_spi_flash(dut, mode, P, cs_by_port, rng)
