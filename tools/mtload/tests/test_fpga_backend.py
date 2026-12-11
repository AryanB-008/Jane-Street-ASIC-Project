"""FpgaUartBackend without hardware or pyserial: a fake serial port that speaks the bridge's
framing and stands in for the chip's SPI memory protocol (WRITE 0x02 / READ 0x03).
The real bridge + chip are tested in fpga/sim/test_fpga.py."""
import asyncio
import os
import struct
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from mtload import Loader  # noqa: E402
from mtload.backends import FpgaUartBackend  # noqa: E402


class FakeBridge:
    """pyserial-like object. Parses [len_hi, len_lo, bytes...] and answers len bytes, as the
    bridge would with a chip behind it (memory = dict of byte address -> value)."""

    def __init__(self, drop=0):
        self.mem = {}
        self.timeout = None
        self.out = bytearray()
        self.frames = []
        self.drop = drop               # reply bytes to lose (simulates a dead link)
        self.closed = False

    def write(self, data):
        data = bytes(data)
        n = (data[0] << 8) | data[1]
        assert len(data) == n + 2, "one write() per frame, length must match the header"
        tx = data[2:]
        self.frames.append(tx)
        rx = bytearray(n)
        cmd = tx[0] if tx else None
        if n >= 4:
            addr = (tx[1] << 16) | (tx[2] << 8) | tx[3]
            if cmd == 0x02:
                for i, b in enumerate(tx[4:]):
                    self.mem[addr + i] = b
            elif cmd == 0x03:
                for i in range(5, n):
                    rx[i] = self.mem.get(addr + i - 5, 0)
        self.out += rx[:max(0, n - self.drop)]
        return len(data)

    def read(self, n):
        r, self.out = bytes(self.out[:n]), self.out[n:]
        return r

    def close(self):
        self.closed = True


def run(coro):
    return asyncio.run(coro)


def test_frame_encoding():
    assert FpgaUartBackend.frame(b"\x03\x80\x00\x30") == b"\x00\x04\x03\x80\x00\x30"
    assert FpgaUartBackend.frame(bytes(300))[:2] == b"\x01\x2c"
    with pytest.raises(ValueError):
        FpgaUartBackend.frame(bytes(0x10000))


def test_write_read_roundtrip_through_loader():
    fake = FakeBridge()
    ld = Loader(FpgaUartBackend(ser=fake))
    data = bytes(range(256)) * 3                       # 3 chunks of 256 (max_chunk)
    run(ld.write(0x40_0010, data))
    assert run(ld.read(0x40_0010, len(data))) == data
    run(ld.write_word(0x80_0010, 0x1234))
    assert run(ld.read_word(0x80_0010)) == 0x1234
    # every UART write was exactly one well-formed frame (checked in FakeBridge.write)
    assert all(len(f) <= 4 + 256 + 1 for f in fake.frames)


def test_empty_frame_sends_nothing():
    fake = FakeBridge()
    assert run(FpgaUartBackend(ser=fake).transfer(b"")) == b""
    assert fake.frames == []


def test_short_reply_raises():
    be = FpgaUartBackend(ser=FakeBridge(drop=1))
    with pytest.raises(IOError):
        run(be.transfer(b"\x03\x80\x00\x30\x00\x00"))


def test_timeout_scales_with_frame_length():
    fake = FakeBridge()
    be = FpgaUartBackend(ser=fake, baud=1_000_000)
    run(be.transfer(bytes(4)))
    t_small = fake.timeout
    run(be.transfer(bytes(60000)))
    assert fake.timeout > t_small and fake.timeout > 60000 * 10 / 1e6


def test_abort_not_supported():
    with pytest.raises(NotImplementedError):
        run(FpgaUartBackend(ser=FakeBridge()).transfer(b"\x00", abort_after_bits=3))


def test_needs_port_or_ser():
    with pytest.raises(ValueError):
        FpgaUartBackend()


def test_missing_pyserial_gives_clear_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "serial", None)   # makes `import serial` fail
    with pytest.raises(ImportError, match="pyserial"):
        FpgaUartBackend("/dev/null-not-a-port")


def test_load_elf_frames(tmp_path):
    """load_elf over the UART backend writes the segment and the PCs (tiny hand-made ELF)."""
    pytest.importorskip("elftools")
    code = struct.pack("<2I", 0x00100073, 0x0000006F)      # ebreak; j .
    elf = _tiny_elf(code)
    p = tmp_path / "t.elf"
    p.write_bytes(elf)
    fake = FakeBridge()
    ld = Loader(FpgaUartBackend(ser=fake))
    assert run(ld.load_elf(str(p), entry_threads=0x1)) == 0
    assert bytes(fake.mem.get(i, 0) for i in range(8)) == code


def _tiny_elf(code):
    """Minimal ELF32 RISC-V executable: one PT_LOAD segment at 0 holding `code`."""
    ehsize, phsize = 52, 32
    off = ehsize + phsize
    eh = struct.pack("<16sHHIIIIIHHHHHH",
                     b"\x7fELF\x01\x01\x01" + bytes(9), 2, 0xF3, 1, 0, ehsize, 0, 0,
                     ehsize, phsize, 1, 40, 0, 0)
    ph = struct.pack("<8I", 1, off, 0, 0, len(code), len(code), 5, 4)
    return eh + ph + code
