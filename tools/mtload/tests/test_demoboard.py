"""Demo board path without hardware: the real firmware (rp2350/mtload_fw.py) runs under CPython
against a fake `ttboard` package whose pins drive a Python model of src/mt_spi_dbg.v, and the
real DemoBoardBackend talks to it through a fake USB serial port that emulates MicroPython's
raw REPL (the uploaded source is exec'd in a thread). So Loader -> DemoBoardBackend -> REPL
upload -> firmware framing -> bit-banged SPI -> chip model is covered end to end.
What this cannot check (the ttboard API itself, USB stdio, timing) is listed as VERIFY in
tools/mtload/README.md."""
import asyncio
import os
import queue
import struct
import sys
import threading
import time
import types

import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "rp2350"))

import mtload_fw  # noqa: E402
from mtload import Loader, ID_VALUE  # noqa: E402
from mtload.backends import DemoBoardBackend, Rp2350Backend  # noqa: E402
from mtload.protocol import DBG_ID, DBG_STATUS  # noqa: E402

PROJECT = "tt_um_metronome_protocol_emu"


# ------------------------------------------------------------------ model of mt_spi_dbg
class SpiDbgModel:
    """Edge-level model of src/mt_spi_dbg.v behind the pins (no clock: every pin change is
    taken as seen by the synchronizers, which holds when the host is slower than clk/4)."""

    def __init__(self):
        self.imem = bytearray(4096)
        self.dmem = bytearray(4096)
        self.running = 0
        self.pc = [0] * 4
        self.regs = [[0] * 16 for _ in range(4)]
        self.steps = []
        self.sck = 0
        self.cs_n = 1
        self.bits = 0           # total bits seen (tests)
        self._reset_frame()

    def _reset_frame(self):
        self.bit_cnt = self.byte_idx = self.tx = self.rx = 0
        self.cmd = self.addr = self.wacc = self.rd_word = 0

    @property
    def miso(self):
        return (self.tx >> 7) & 1

    def pins(self, sck, cs_n, mosi):
        if cs_n:
            self._reset_frame()                # CS_n high: back to idle, MISO low
        elif sck and not self.sck:
            self._rise(mosi)
        self.sck, self.cs_n = sck, cs_n

    def _word(self, addr):
        region = addr >> 22
        if region < 2:
            if self.running:
                return 0
            mem = self.dmem if region == 1 else self.imem
            a = addr & 0xFFC
            return int.from_bytes(mem[a:a + 4], "little")
        w = (addr >> 2) & 0x3FF
        if w >> 6 == 1:
            return self.regs[(w >> 4) & 3][w & 15]
        if w == 0:
            return self.running
        if 4 <= w <= 7:
            return self.pc[w - 4]
        if w == 8:
            return sum((0 if self.running >> h & 1 else 1) << (3 * h) for h in range(4))
        if w == 0xC:
            return ID_VALUE
        return 0

    def _rise(self, mosi):
        self.bits += 1
        byte_in = ((self.rx << 1) | mosi) & 0xFF
        self.rx = byte_in
        self.tx = (self.tx << 1) & 0xFF
        self.bit_cnt += 1
        if self.bit_cnt < 8:
            return
        self.bit_cnt = 0
        idx = self.byte_idx
        self.byte_idx = min(idx + 1, 5)
        if idx == 0:
            self.cmd = byte_in
            return
        if idx <= 3:
            self.addr = ((self.addr << 8) | byte_in) & 0xFFFFFF
            if idx == 3 and self.cmd == 0x03:
                self.rd_word = self._word(self.addr)
            return
        a = self.addr
        self.addr = (a + 1) & 0xFFFFFF
        if self.cmd == 0x02:
            region = a >> 22
            if region < 2:
                if not self.running:
                    (self.dmem if region == 1 else self.imem)[a & 0xFFF] = byte_in
            else:
                word = (byte_in << 24) | self.wacc        # wword = {byte_in, wacc}
                self.wacc = word >> 8
                if a & 3 == 3:                             # lane 3 completes the word
                    self._dbg_write(a, word)
        elif self.cmd == 0x03:
            self.tx = (self.rd_word >> (8 * (a & 3))) & 0xFF
            if a & 3 == 3:
                self.rd_word = self._word(self.addr)

    def _dbg_write(self, a, v):
        w = (a >> 2) & 0x3FF
        if w >> 6 == 1:
            h, r = (w >> 4) & 3, w & 15
            if r:
                self.regs[h][r] = v
        elif w == 0:
            self.running = v & 0xF
        elif w == 1:
            self.steps.append(v & 0xF)
        elif 4 <= w <= 7:
            self.pc[w - 4] = v & 0xFFC


# ------------------------------------------------------------------ fake ttboard
class FakePort:
    def __init__(self, board, name):
        self.board, self.name = board, name

    @property
    def value(self):
        return self.board.ui if self.name == "ui_in" else self.board.uo()

    @value.setter
    def value(self, v):
        assert self.name == "ui_in", "uo_out is read-only"
        self.board.set_ui(v)

    def __getitem__(self, i):
        return (self.value >> i) & 1

    def __setitem__(self, i, v):
        self.value = (self.board.ui & ~(1 << i)) | ((1 if v else 0) << i)


class FakePin:
    """machine.Pin-style callable pin (the tt.in<i> / tt.out<i> style)."""

    def __init__(self, port, i):
        self.port, self.i = port, i

    def __call__(self, *v):
        if v:
            self.port[self.i] = v[0]
            return None
        return self.port[self.i]


class FakeDemoBoard:
    instance = None
    callable_pins = False       # tests switch between the two pin styles

    def __init__(self):
        self.chip = SpiDbgModel()
        self.ui = 0
        self.mode = None
        self.clock_hz = None
        self.enabled = None
        self.resets = []
        self.ui_writes = 0
        self.ui_in = FakePort(self, "ui_in")
        self.uo_out = FakePort(self, "uo_out")
        board = self

        class Proj:
            def enable(self):
                board.enabled = PROJECT

        self.shuttle = types.SimpleNamespace(**{PROJECT: Proj()})
        if self.callable_pins:
            for i in range(8):
                setattr(self, "in%d" % i, FakePin(self.ui_in, i))
                setattr(self, "out%d" % i, FakePin(self.uo_out, i))

    @classmethod
    def get(cls):
        if cls.instance is None:
            cls.instance = cls()
        return cls.instance

    def set_ui(self, v):
        assert self.mode == "ASIC_RP_CONTROL", "ui_in written before the RP2350 drives it"
        self.ui = v & 0xFF
        self.ui_writes += 1
        if self.resets and self.resets[-1] is False:
            self.chip.pins(v & 1, (v >> 1) & 1, (v >> 2) & 1)

    def uo(self):
        return (self.chip.miso << 7) | 0x55

    def clock_project_PWM(self, hz):
        self.clock_hz = hz

    def reset_project(self, b):
        self.resets.append(b)
        if b:
            self.chip.__init__()


@pytest.fixture
def ttboard(monkeypatch):
    FakeDemoBoard.instance = None
    FakeDemoBoard.callable_pins = False
    pkg = types.ModuleType("ttboard")
    demoboard = types.ModuleType("ttboard.demoboard")
    demoboard.DemoBoard = FakeDemoBoard
    mode = types.ModuleType("ttboard.mode")
    mode.RPMode = types.SimpleNamespace(ASIC_RP_CONTROL="ASIC_RP_CONTROL")
    monkeypatch.setitem(sys.modules, "ttboard", pkg)
    monkeypatch.setitem(sys.modules, "ttboard.demoboard", demoboard)
    monkeypatch.setitem(sys.modules, "ttboard.mode", mode)
    return FakeDemoBoard


# ------------------------------------------------------------------ fake USB serial + REPL
class FakeBoardSerial:
    """pyserial-like USB CDC port of a board running MicroPython. Emulates the friendly REPL
    (ignores input), raw REPL (Ctrl-A, code, Ctrl-D -> "OK" then exec in a thread with the
    firmware's stdio wired to this port), and Ctrl-B."""

    def __init__(self):
        self.timeout = 1.0
        self.out = bytearray()
        self.cv = threading.Condition()
        self.state = "friendly"
        self.code = bytearray()
        self.fw_in = None
        self.thread = None
        self.error = None
        self.closed = False
        self.written = bytearray()

    # board -> host
    def _emit(self, b):
        with self.cv:
            self.out += b
            self.cv.notify_all()

    def read(self, n):
        t_end = time.monotonic() + (self.timeout or 0)
        with self.cv:
            while len(self.out) < n and time.monotonic() < t_end:
                self.cv.wait(t_end - time.monotonic())
            r, self.out = bytes(self.out[:n]), self.out[n:]
        return r

    def reset_input_buffer(self):
        with self.cv:
            self.out.clear()

    # host -> board
    def write(self, data):
        data = bytes(data)
        self.written += data
        for c in data:
            self._byte(c)
        return len(data)

    def _byte(self, c):
        if self.state == "serving":
            self.fw_in.put(c)
        elif c == 0x01:
            self.state = "raw"
            self.code.clear()
            self._emit(b"raw REPL; CTRL-B to exit\r\n>")
        elif self.state == "raw":
            if c == 0x04:
                self._emit(b"OK")
                self._exec(bytes(self.code).decode())
            elif c == 0x02:
                self.state = "friendly"
            else:
                self.code.append(c)
        elif self.state == "after":
            if c == 0x02:
                self.state = "friendly"

    def _exec(self, src):
        q = queue.Queue()
        self.fw_in = q

        def rd(n, timeout_ms):
            buf = bytearray()
            while len(buf) < n:
                try:
                    buf.append(q.get(timeout=None if timeout_ms is None else timeout_ms / 1000))
                except queue.Empty:
                    break
            return bytes(buf)

        def run():
            try:
                ns = {"__name__": "__main__", "_MTLOAD_IO": (rd, self._emit)}
                print("ttboard: enabling project (log line the host must skip)", file=sys.stderr)
                self._emit(b"INFO: project enabled\r\n")
                exec(compile(src, "<raw REPL>", "exec"), ns)
            except BaseException as e:          # noqa: BLE001
                self.error = e
                self._emit(b"\x04Traceback: %s\x04>" % repr(e).encode())
            else:
                self._emit(b"\x04\x04>")
            self.state = "after"

        self.state = "serving"
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def close(self):
        if self.thread:
            self.thread.join(2)
        self.closed = True


def run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------------ firmware unit tests
def make_board(ttboard, callable_pins=False, clock_hz=60_000_000):
    ttboard.callable_pins = callable_pins
    tt = mtload_fw.open_board(PROJECT, clock_hz)
    return tt, mtload_fw.make_spi(tt, clock_hz)


@pytest.mark.parametrize("callable_pins", [False, True])
def test_open_board_and_spi_id(ttboard, callable_pins):
    tt, spi = make_board(ttboard, callable_pins)
    assert tt.enabled == PROJECT and tt.mode == "ASIC_RP_CONTROL"
    assert tt.clock_hz == 60_000_000 and tt.resets == [True, False]
    assert tt.ui & 0b111 == 0b010                       # idle: CS_n high, SCK/MOSI low
    rx = spi.transfer(bytes([0x03, 0x80, 0x00, 0x30, 0, 0, 0, 0, 0]))
    assert struct.unpack("<I", bytes(rx[5:])) == (ID_VALUE,)
    assert tt.chip.bits == 9 * 8 and tt.ui & 0b111 == 0b010


def test_half_period():
    assert mtload_fw.half_period_us(60_000_000) == 0
    assert mtload_fw.half_period_us(1_000_000) == 4       # 4 clocks per half SCK period
    assert mtload_fw.half_period_us(10_000) == 400


def test_serve_loop_framing_and_commands(ttboard):
    tt, spi = make_board(ttboard)
    inp = bytearray(
        b"\x00\x09" + bytes([0x03, 0x80, 0x00, 0x30, 0, 0, 0, 0, 0])   # read ID
        + b"\x00\x00\x07"                                             # unknown cmd: ignored
        + b"\x00\x00\x01\x00\x03"                                     # capture 3
        + b"\x00\x00\x02"                                             # reset
        + b"\x00\x00\x00"                                             # exit
        + b"\x00\x01\xff")                                            # never reached
    out = bytearray()

    def rd(n, timeout_ms):
        r = bytes(inp[:n])
        del inp[:n]
        return r

    mtload_fw.serve_loop(rd, out.extend, spi,
                         capture=lambda n: mtload_fw.capture(tt, n),
                         reset=lambda: mtload_fw.reset_chip(tt))
    assert out[:9][5:] == struct.pack("<I", ID_VALUE)
    assert out[9:12] == bytes([0x55] * 3)                  # uo_out samples, MISO idle low
    assert out[16:] == b"RST\n"
    assert inp == b"\x00\x01\xff"


def test_stalled_frame_is_dropped(ttboard):
    tt, spi = make_board(ttboard)
    chunks = [b"\x00\x05", b"\x02\x40"]          # header says 5 bytes, only 2 come, then stall
    chunks += [b"\x00\x05", b"\x02\x40\x00\x00\xAB", b""]
    out = bytearray()
    writes_before = tt.ui_writes

    def rd(n, timeout_ms):
        return chunks.pop(0) if chunks else b""

    mtload_fw.serve_loop(rd, out.extend, spi)
    assert len(out) == 5                          # only the complete frame was answered
    assert tt.chip.dmem[0] == 0xAB
    assert tt.chip.bits == 5 * 8                  # the stalled frame never reached the pins
    assert tt.ui_writes > writes_before


# ------------------------------------------------------------------ end to end
@pytest.fixture
def board(ttboard):
    ser = FakeBoardSerial()
    be = DemoBoardBackend(ser=ser, clock_hz=50_000_000, start_timeout=5)
    yield be, ser
    if be.started:
        be.close()


def test_upload_handshake(board):
    be, ser = board
    assert be.started and ser.state == "serving"
    tt = FakeDemoBoard.instance
    assert tt.clock_hz == 50_000_000 and tt.enabled == PROJECT
    assert b"serve('tt_um_metronome_protocol_emu', 50000000)" in ser.written


def test_loader_end_to_end(board, tmp_path):
    be, ser = board
    chip = FakeDemoBoard.instance.chip
    ld = Loader(be)
    assert run(ld.chip_id()) == ID_VALUE
    assert run(ld.read_word(DBG_STATUS)) == 0x249
    data = bytes((i * 7 + 3) & 0xFF for i in range(700))   # several 256-byte chunks
    run(ld.write(0x40_0000 + 12, data))
    assert bytes(chip.dmem[12:712]) == data
    assert run(ld.read(0x40_0000 + 12, 700)) == data
    # every 0x03 (READ cmd, also Ctrl-C) and 0x04 (Ctrl-D) byte went through as data
    run(ld.write_reg(2, 5, 0xDEADBEEF))
    assert run(ld.read_reg(2, 5)) == 0xDEADBEEF
    run(ld.write_pc(1, 0x40))
    assert run(ld.read_pc(1)) == 0x40
    run(ld.step(3))
    assert chip.steps == [8]
    # load an ELF and start thread 0
    pytest.importorskip("elftools")
    from test_fpga_backend import _tiny_elf
    code = struct.pack("<2I", 0x00100073, 0x0000006F)
    p = tmp_path / "t.elf"
    p.write_bytes(_tiny_elf(code))
    assert run(ld.load_elf(str(p), entry_threads=1)) == 0
    assert bytes(chip.imem[:8]) == code
    run(ld.run(1))
    assert run(ld.status()) == [0, 1, 1, 1]
    assert run(ld.read(0, 8)) == bytes(8)          # memories read 0 while running (as RTL)


def test_capture_and_reset(board):
    be, ser = board
    samples, us = be.capture(100)
    assert samples == bytes([0x55]) * 100 and us >= 0
    ld = Loader(be)
    run(ld.run(0xF))
    be.reset_chip()
    assert run(ld.running()) == 0


def test_close_exits_firmware(board):
    be, ser = board
    be.close()
    ser.thread.join(2)
    assert not ser.thread.is_alive() and ser.error is None
    assert ser.state == "friendly" and ser.closed


def test_project_missing_gives_clear_error(ttboard):
    ser = FakeBoardSerial()
    with pytest.raises(RuntimeError, match="did not start"):
        DemoBoardBackend(ser=ser, project="tt_um_nope", start_timeout=1)
    assert isinstance(ser.error, RuntimeError)


def test_backend_basics(ttboard):
    assert Rp2350Backend is DemoBoardBackend
    assert DemoBoardBackend.frame(b"\x03\x80") == b"\x00\x02\x03\x80"
    with pytest.raises(ValueError):
        DemoBoardBackend(ser=FakeBoardSerial(), start=False, clock_hz=66_000_000)
    be = DemoBoardBackend(ser=FakeBoardSerial(), start=False)
    assert run(be.transfer(b"")) == b""
    with pytest.raises(NotImplementedError):
        run(be.transfer(b"\x00", abort_after_bits=1))
    with pytest.raises(IOError):                   # nothing serving: no reply
        be.ser.timeout = 0
        be._timeout = lambda n: 0.05
        run(be.transfer(b"\x03\x80\x00\x30\x00"))


def test_missing_pyserial_gives_clear_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "serial", None)
    with pytest.raises(ImportError, match="pyserial"):
        DemoBoardBackend("/dev/null-not-a-port")


def test_cli_accepts_demoboard(monkeypatch):
    import mtload.__main__ as cli
    seen = {}

    def fake_run(a, port):
        seen.update(backend=a.backend, port=port, clock=a.clock_mhz)
    monkeypatch.setattr(cli, "_run_demoboard", fake_run)
    monkeypatch.setattr(sys, "argv", ["mtload", "--backend", "demoboard", "--clock-mhz", "50",
                                      "x.elf"])
    cli.main()
    assert seen == {"backend": "demoboard", "port": None, "clock": 50.0}
    monkeypatch.setattr(sys, "argv", ["mtload", "--backend", "demoboard", "--port",
                                      "/dev/ttyACM3", "x.elf"])
    cli.main()
    assert seen["port"] == "/dev/ttyACM3"
