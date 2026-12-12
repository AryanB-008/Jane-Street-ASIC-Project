# mtload_fw.py -- Metronome SPI load/debug bridge for the Tiny Tapeout demo board.
#
# Runs on the demo board's RP2350 under Tiny Tapeout's MicroPython SDK (tt-micropython-
# firmware, package `ttboard`). It does what the FPGA's UART->SPI bridge does, over the USB
# serial port: the host (tools/mtload DemoBoardBackend) sends [len_hi, len_lo, tx bytes...],
# this script bit-bangs one SPI mode-0 frame (CS_n low for the whole frame) on the chip's
# load/debug pins and writes back exactly len received (MISO) bytes.
#
# Pins (docs/info.md): ui_in[0] SCK, ui_in[1] CS_n, ui_in[2] MOSI, uo_out[7] MISO.
#
# Extensions (a frame of length 0 is never sent by the loader, so len 0 starts a command):
#   [0, 0, 0]               leave serve() and return to the REPL (no reply)
#   [0, 0, 1, n_hi, n_lo]   logic capture: n samples of uo_out as fast as possible; reply is
#                           the n sample bytes then the elapsed time in us (4 bytes, LE)
#   [0, 0, 2]               pulse the project reset (rst_n); reply b"RST\n"
# Anything that stalls for STALL_MS in the middle of a frame or command is dropped without
# touching the chip, so a host that died mid-frame cannot leave the bridge out of step.
#
# Use: the host normally uploads this file through the raw REPL and calls serve() itself
# (python -m mtload --backend demoboard ...). By hand, after copying it to the board:
#     import mtload_fw; mtload_fw.serve()
#
# Every assumption about the ttboard API or MicroPython's USB stdio is marked VERIFY; the
# owner checks them on hardware (list in tools/mtload/README.md). The pure logic (framing,
# bit-bang) is tested under CPython with a fake ttboard (tools/mtload/tests/test_demoboard.py).

import time

try:
    from time import sleep_us, ticks_us, ticks_diff          # MicroPython
except ImportError:                                           # CPython (tests)
    def sleep_us(us):
        time.sleep(us / 1e6)

    def ticks_us():
        return int(time.monotonic() * 1e6)

    def ticks_diff(a, b):
        return a - b

PROJECT = "tt_um_metronome_protocol_emu"
CLOCK_HZ = 60_000_000          # design target; anything slower also works
BANNER = b"MTLOAD-FW 1\n"
STALL_MS = 100
MAX_LEN = 0xFFFF

PIN_SCK, PIN_CS, PIN_MOSI, PIN_MISO = 0, 1, 2, 7

try:
    _MTLOAD_IO                 # tests inject (reader, writer) into the exec namespace
except NameError:
    _MTLOAD_IO = None


# ------------------------------------------------------------------------------ SPI
def half_period_us(clock_hz):
    """Extra delay per half SCK period. The chip synchronizes SCK/CS_n/MOSI into its clock and
    needs SCK <= clk/4; MISO is valid about 5 clocks after an SCK rising edge. 4 clocks per
    half period (like SimBackend div=8) covers both. At MHz clocks the Python bit-bang is far
    slower than that already, so no delay is added."""
    if clock_hz >= 2_000_000:
        return 0
    return (4_000_000 + clock_hz - 1) // clock_hz


class Spi:
    """SPI mode 0, MSB first, bit-banged through four functions: sck(v), cs(v), mosi(v) set a
    pin; miso() reads one."""

    def __init__(self, sck, cs, mosi, miso, half_us=0):
        self.sck, self.cs, self.mosi, self.miso = sck, cs, mosi, miso
        self.half_us = half_us
        self.idle()

    def idle(self):
        self.sck(0)
        self.mosi(0)
        self.cs(1)

    def _wait(self):
        if self.half_us:
            sleep_us(self.half_us)

    def transfer(self, tx):
        sck, mosi, miso, wait = self.sck, self.mosi, self.miso, self._wait
        rx = bytearray(len(tx))
        sck(0)
        self.cs(0)
        wait()
        for k in range(len(tx)):
            b = tx[k]
            v = 0
            for i in range(7, -1, -1):
                mosi((b >> i) & 1)
                wait()
                v = (v << 1) | (1 if miso() else 0)     # sample before the rising edge
                sck(1)
                wait()
                sck(0)
            rx[k] = v
        wait()
        self.idle()
        wait()                     # CS_n high time between frames (>= 3 chip clocks)
        wait()
        return rx


# ------------------------------------------------------------------------------ framing
def serve_loop(rd, wr, spi, capture=None, reset=None):
    """rd(n, timeout_ms) -> bytes (short on timeout; timeout None blocks, b"" means the input
    closed); wr(bytes). Returns when told to exit (or on end of input)."""
    while True:
        h = rd(2, None)
        if len(h) < 2:
            if not h:
                return
            h += rd(1, STALL_MS)
            if len(h) < 2:
                continue
        n = (h[0] << 8) | h[1]
        if n == 0:
            op = rd(1, STALL_MS)
            if not op:
                continue
            op = op[0]
            if op == 0:
                return
            if op == 1:
                a = rd(2, STALL_MS)
                if len(a) < 2:
                    continue
                cnt = (a[0] << 8) | a[1]
                samples, us = capture(cnt) if capture else (bytes(cnt), 0)
                wr(bytes(samples) + bytes([us & 0xFF, (us >> 8) & 0xFF, (us >> 16) & 0xFF,
                                           (us >> 24) & 0xFF]))
            elif op == 2:
                if reset:
                    reset()
                wr(b"RST\n")
            continue                                  # unknown command: ignored
        tx = rd(n, STALL_MS)
        if len(tx) < n:
            continue                                  # stalled frame: dropped, chip untouched
        wr(bytes(spi.transfer(tx)))


# ------------------------------------------------------------------------------ board
def _pin_out(tt, i):
    """A function v -> None that sets ui_in[i]. VERIFY: which pin objects the installed SDK
    has. Tried in order: tt.in<i> / tt.pins.ui_in<i> called as pin(v) (machine.Pin style),
    then item assignment on the port, tt.ui_in[i] = v (read-modify-write, slower)."""
    for p in (getattr(tt, "in%d" % i, None),
              getattr(getattr(tt, "pins", None), "ui_in%d" % i, None)):
        if p is not None and callable(p):
            return p
    port = tt.ui_in

    def f(v):
        port[i] = v
    return f


def _pin_in(tt, i):
    """A function () -> 0/1 reading uo_out[i]. VERIFY as in _pin_out (tt.out<i>() or
    tt.pins.uo_out<i>(), else tt.uo_out[i])."""
    for p in (getattr(tt, "out%d" % i, None),
              getattr(getattr(tt, "pins", None), "uo_out%d" % i, None)):
        if p is not None and callable(p):
            return p
    port = tt.uo_out

    def f():
        return port[i]
    return f


def _uo_value(tt):
    """() -> the whole uo_out byte. VERIFY: tt.uo_out.value is the port as an int."""
    port = tt.uo_out

    def f():
        return int(port.value)
    return f


def open_board(project=PROJECT, clock_hz=CLOCK_HZ):
    """Select the project, drive ui_in from the RP2350, park the SPI pins idle, start the
    clock and reset the chip. Returns the DemoBoard object."""
    from ttboard.demoboard import DemoBoard        # VERIFY: module and class name
    from ttboard.mode import RPMode                # VERIFY: module and enum name
    try:
        tt = DemoBoard.get()                       # VERIFY: singleton accessor (SDK v2)
    except AttributeError:
        tt = DemoBoard()                           # older SDKs construct it directly
    proj = getattr(tt.shuttle, project, None)      # VERIFY: projects are shuttle attributes
    if proj is None:
        raise RuntimeError("project %s not found on this chip's shuttle" % project)
    proj.enable()                                  # VERIFY: enable() selects it in the mux
    tt.mode = RPMode.ASIC_RP_CONTROL               # VERIFY: RP2350 drives ui_in (not DIPs)
    tt.ui_in.value = 1 << PIN_CS                   # VERIFY: port .value write; CS_n high
    tt.clock_project_PWM(clock_hz)                 # VERIFY: name; check the achieved freq
    reset_chip(tt)
    return tt


def reset_chip(tt):
    tt.reset_project(True)                         # VERIFY: True = hold rst_n low
    time.sleep(0.01)                               # many clocks even at slow clocks
    tt.reset_project(False)
    time.sleep(0.01)


def make_spi(tt, clock_hz=CLOCK_HZ):
    return Spi(_pin_out(tt, PIN_SCK), _pin_out(tt, PIN_CS), _pin_out(tt, PIN_MOSI),
               _pin_in(tt, PIN_MISO), half_period_us(clock_hz))


def capture(tt, n, uo=None):
    """Logic capture helper: n samples of uo_out (all 8 pins) back to back, as fast as the
    interpreter goes (a few hundred kHz at best; check the returned time). Returns
    (bytearray samples, elapsed us). Also handy from the REPL: capture(DemoBoard.get(), 1000)."""
    uo = uo or _uo_value(tt)
    buf = bytearray(n)
    t0 = ticks_us()
    for k in range(n):
        buf[k] = uo()
    return buf, ticks_diff(ticks_us(), t0)


def _board_io():
    """USB serial as raw bytes. VERIFY: sys.stdin.buffer / sys.stdout.buffer pass bytes through
    unchanged (no CR/LF translation) and select.poll works on sys.stdin on the RP2350 port."""
    import sys
    import select
    sin, sout = sys.stdin.buffer, sys.stdout.buffer
    poll = select.poll()
    poll.register(sys.stdin, select.POLLIN)

    def rd(n, timeout_ms):
        if timeout_ms is None:
            return sin.read(n)
        buf = bytearray()
        while len(buf) < n:
            if not poll.poll(timeout_ms):
                break
            buf += sin.read(1)
        return bytes(buf)

    def wr(b):
        sout.write(b)
        if hasattr(sout, "flush"):
            sout.flush()
    return rd, wr


def serve(project=PROJECT, clock_hz=CLOCK_HZ, io=None):
    """Set up the board, print BANNER, then bridge frames until told to exit."""
    tt = open_board(project, clock_hz)
    spi = make_spi(tt, clock_hz)
    rd, wr = io or _MTLOAD_IO or _board_io()
    try:
        import micropython
        micropython.kbd_intr(-1)       # byte 0x03 (READ) must not raise KeyboardInterrupt
    except ImportError:
        micropython = None
    try:
        wr(BANNER)
        uo = _uo_value(tt)
        serve_loop(rd, wr, spi, capture=lambda n: capture(tt, n, uo),
                   reset=lambda: reset_chip(tt))
    finally:
        spi.idle()
        if micropython:
            micropython.kbd_intr(3)
