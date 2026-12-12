"""UART and SPI C drivers (sw/lib/uart.c, spi.c) on the ISS, against small Python far ends
that work cycle by cycle on the ISS pins (Plan 2, Tasks 4-5). The RTL versions of these
checks, with the cocotb device models and sigrok, are in test/test_protocols.py."""
import os
import random
import subprocess
import sys

import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
SW = os.path.abspath(os.path.join(HERE, "..", "..", "sw"))

from metronome.elf import load_elf, symbol  # noqa: E402
from metronome.iss import Machine, DMEM_BASE, HALT_EBREAK  # noqa: E402

UIO0 = 7


def build(name):
    """make, serialized across pytest-xdist workers (parallel makes of one file race)."""
    import fcntl
    os.makedirs(os.path.join(SW, "build"), exist_ok=True)
    with open(os.path.join(SW, "build", ".lock"), "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        subprocess.run(["make", "-s", "-C", SW, f"build/{name}.elf"], check=True)
    return os.path.join(SW, "build", f"{name}.elf")


class Prog:
    def __init__(self, name):
        self.elf = build(name)
        im, dm, entry = load_elf(self.elf)
        self.m = Machine()
        self.m.load_imem(im)
        self.m.load_dmem(dm)
        self.m.start_pc[0] = entry

    def addr(self, name):
        return symbol(self.elf, name) - DMEM_BASE

    def set_word(self, name, v, index=0):
        self.m.dmem[self.addr(name) // 4 + index] = v & 0xFFFF_FFFF

    def word(self, name, index=0):
        return self.m.dmem[self.addr(name) // 4 + index]

    def set_bytes(self, name, data):
        a = self.addr(name)
        for i, b in enumerate(data):
            w, sh = (a + i) // 4, 8 * ((a + i) % 4)
            self.m.dmem[w] = (self.m.dmem[w] & ~(0xFF << sh)) | (b << sh)

    def bytes(self, name, n):
        a = self.addr(name)
        return bytes((self.m.dmem[(a + i) // 4] >> (8 * ((a + i) % 4))) & 0xFF for i in range(n))


PARITY = {0: None, 1: "even", 2: "odd"}


def uart_frames(data, P, bits=8, parity=None, stop=1):
    """Per-cycle levels of a UART line sending `data` back to back."""
    out = []
    for v in data:
        fb = [0] + [(v >> i) & 1 for i in range(bits)]
        if parity:
            p = bin(v & ((1 << bits) - 1)).count("1") & 1
            fb.append(p if parity == "even" else p ^ 1)
        fb += [1] * stop
        for b in fb:
            out += [b] * P
    return out


def uart_decode(levels, P, bits=8, parity=None, stop=1):
    """Decode a per-cycle level list (mid-bit sampling); returns [(start_cycle, value, ok)]."""
    out, c = [], 1
    n = bits + (1 if parity else 0) + stop
    while c < len(levels):
        if levels[c - 1] == 1 and levels[c] == 0:
            if c + P // 2 + n * P >= len(levels):
                break
            s = [levels[c + P // 2 + i * P] for i in range(n + 1)]
            v = sum(b << i for i, b in enumerate(s[1:bits + 1]))
            ok = s[0] == 0 and all(s[bits + 1 + (1 if parity else 0):])
            out.append((c, v, ok))
            c += P // 2 + n * P
        c += 1
    return out


@pytest.mark.parametrize("P,fmt", [(2, (8, 0, 1)), (3, (8, 0, 1)), (16, (8, 0, 1)),
                                   (17, (7, 1, 2)), (10, (5, 2, 1)), (9, (9, 1, 1))])
def test_uart_hello_iss(P, fmt):
    rng = random.Random(P)
    bits, par, stop = fmt
    text = bytes(rng.randrange(1, 1 << min(bits, 8)) for _ in range(12))
    p = Prog("uart_hello")
    for k, v in (("period", P), ("data_bits", bits), ("parity", par), ("stop_bits", stop)):
        p.set_word(k, v)
    p.set_bytes("text", text + b"\0")
    m = p.m
    m.enable(1)
    tx = []
    for _ in range(200_000):
        m.step()
        tx.append(m.pad_val & 1)
        if m.status[0] != 0:
            break
    assert m.status[0] == HALT_EBREAK and p.word("done") == 1
    got = uart_decode(tx, P, bits, PARITY[par], stop)
    assert [v for _, v, _ in got] == list(text)
    assert all(ok for _, _, ok in got)
    starts = [s for s, _, _ in got]
    frame = (1 + bits + (1 if par else 0) + stop) * P
    if frame >= 200:   # below that the C loop (about 30 instructions per byte) is the limit
        assert all(b - a == frame for a, b in zip(starts, starts[1:])), "gaps between bytes"


def run_echo(P, data, timeout_bits=0, gap=0, fmt=(8, 0, 1), rx_pin=UIO0, extra=3000,
             rx_thread=1):
    bits, par, stop = fmt
    p = Prog("uart_echo")
    for k, v in (("period", P), ("rx_pin", rx_pin), ("timeout_bits", timeout_bits),
                 ("rx_thread", rx_thread),
                 ("data_bits", bits), ("parity", par), ("stop_bits", stop)):
        p.set_word(k, v)
    m = p.m
    m.gpio_in = 1 << rx_pin
    m.enable(1)
    line = [1] * 2000                     # program start-up (~500 cycles)
    for v in data:
        line += uart_frames([v], P, bits, PARITY[par], stop) + [1] * gap
    line += [1] * (extra + 14 * P)
    tx = []
    for lv in line:
        m.gpio_in = lv << rx_pin
        m.step()
        tx.append(m.pad_val & 1)
    return p, uart_decode(tx, P, bits, PARITY[par], stop)


# (P, rx_thread, idle gap between the bytes sent to the chip)
@pytest.mark.parametrize("P,rx_thread,gap", [(53, 1, 0), (56, 1, 0), (64, 1, 0), (521, 1, 0),
                                             (40, 0, 400), (64, 0, 300), (256, 0, 0),
                                             (521, 0, 0)])
def test_uart_echo_iss(P, rx_thread, gap):
    rng = random.Random(P)
    data = bytes(rng.randrange(256) for _ in range(10 if P > 100 else 40))
    p, got = run_echo(P, data, rx_thread=rx_thread, gap=gap)
    assert [p.word("errors", i) for i in range(5)] == [0] * 5
    assert p.word("overruns") == 0
    assert p.word("received") == len(data)
    assert p.bytes("rxbuf", len(data)) == data
    assert [v for _, v, _ in got] == list(data)


# Plan 3 Task 1: with start on event the caller's own thread receives back to back. Measured
# smallest P (24 random bytes, no gaps; every larger even P passes): in the caller's thread
# 8N1 22 (with uart_getc_timeout 26), 8E1 54 (timeout 58); with the receive thread 8N1 16 (the
# lowest P tried; timeout 30), 8E1 48 (timeout 64). Before start on event the in-thread echo
# needed P >= ~256.
@pytest.mark.parametrize("P,fmt,timeout_bits", [(22, (8, 0, 1), 0), (34, (8, 0, 1), 0),
                                                (26, (8, 0, 1), 30), (54, (8, 1, 1), 0),
                                                (58, (8, 1, 1), 30), (80, (7, 2, 2), 0)])
def test_uart_echo_in_thread_back_to_back_iss(P, fmt, timeout_bits):
    rng = random.Random(P * 3)
    data = [rng.randrange(1 << min(fmt[0], 8)) for _ in range(40)]
    p, got = run_echo(P, data, rx_thread=0, fmt=fmt, timeout_bits=timeout_bits)
    assert [p.word("errors", i) for i in range(5)] == [0] * 5
    assert p.word("received") == len(data)
    assert [v for _, v, _ in got] == data


@pytest.mark.parametrize("fmt", [(7, 1, 1), (8, 2, 2), (5, 0, 1), (9, 1, 1)])
def test_uart_echo_formats_iss(fmt):
    rng = random.Random(fmt[0])
    data = [rng.randrange(1 << fmt[0]) for _ in range(12)]
    p, got = run_echo(56, data, fmt=fmt)
    assert p.word("received") == len(data)
    assert [v for _, v, _ in got] == data


@pytest.mark.parametrize("rx_thread", [0, 1])
def test_uart_echo_timeout_iss(rx_thread):
    rng = random.Random(9)
    data = bytes(rng.randrange(256) for _ in range(16))
    P = 64
    # gaps longer than the timeout: every byte comes after at least one timeout
    p, got = run_echo(P, data, timeout_bits=30, gap=P * 45, rx_thread=rx_thread)
    assert p.word("received") == len(data)
    assert p.word("timeouts") >= len(data)
    assert [v for _, v, _ in got] == list(data)
    # bytes closer than the timeout
    p, got = run_echo(P, data, timeout_bits=30, gap=0 if rx_thread else 600,
                      rx_thread=rx_thread)
    assert p.word("received") == len(data)
    assert [v for _, v, _ in got] == list(data)


@pytest.mark.parametrize("rx_thread", [0, 1])
def test_uart_echo_errors_iss(rx_thread):
    """A low stop bit is a framing error, wrong parity a parity error; the receiver resyncs
    and the following good bytes still come through."""
    P = 64
    p = Prog("uart_echo")
    p.set_word("period", P)
    p.set_word("parity", 1)
    p.set_word("rx_thread", rx_thread)
    m = p.m
    m.gpio_in = 1 << UIO0
    m.enable(1)
    gap = [1] * (0 if rx_thread else 16 * P)   # in-thread receive with parity is slow
    good = uart_frames([0x5A], P, parity="even")
    badpar = uart_frames([0x5B], P, parity="odd")
    badstop = good[:-P] + [0] * P
    line = ([1] * 2000 + good + gap + badpar + gap + good + [1] * 30 * P + badstop
            + [1] * 30 * P + good + gap + good + [1] * 30 * P)
    tx = []
    for lv in line:
        m.gpio_in = lv << UIO0
        m.step()
        tx.append(m.pad_val & 1)
    assert p.word("received") == 4
    assert [p.word("errors", i) for i in range(5)] == [0, 0, 1, 1, 0]
    assert [v for _, v, _ in uart_decode(tx, P, parity="even")] == [0x5A] * 4


@pytest.mark.parametrize("rx_thread", [0, 1])
@pytest.mark.parametrize("P,pct", [(64, 4), (64, -4), (56, 4), (40, 4), (40, -4)])
def test_uart_echo_baud_error_back_to_back_iss(P, pct, rx_thread):
    """A sender a few % fast (or slow) sending back to back: its next start edge comes only a
    few cycles after our stop-bit sample, so the start-bit watcher must be re-armed right
    after the RX word arrives (the full-chip test_uart_rx_framing_and_baud_errors caught a
    re-arm 15 cycles late)."""
    data = bytes([0x33, 0x44, 0x55, 0x66, 0x00, 0xFF, 0xA5, 0x5A])
    Ps = P - P * pct // 100
    p = Prog("uart_echo")
    p.set_word("period", P)
    p.set_word("rx_thread", rx_thread)
    m = p.m
    m.gpio_in = 1 << UIO0
    m.enable(1)
    line = [1] * 2000 + uart_frames(data, Ps) + [1] * (40 * P)
    tx = []
    for lv in line:
        m.gpio_in = lv << UIO0
        m.step()
        tx.append(m.pad_val & 1)
    assert [p.word("errors", i) for i in range(5)] == [0] * 5
    assert p.word("received") == len(data)
    assert [v for _, v, _ in uart_decode(tx, P)] == list(data)


# ---------------------------------------------------------------------------------- SPI

class IssFlash:
    """Minimal SPI NOR flash on ISS pins (any mode), evaluated once per cycle: JEDEC ID,
    WREN, RDSR, PP, READ. MISO goes to gpio_in pin `miso`."""

    def __init__(self, mode, sck=1, mosi=2, cs=3, miso=8, busy_cycles=2000):
        self.cpol, self.cpha = mode >> 1, mode & 1
        self.sck, self.mosi, self.cs, self.miso = sck, mosi, cs, miso
        self.mem = bytearray(b"\xff" * 4096)
        self.wel, self.busy, self.busy_cycles = False, 0, busy_cycles
        self.last_sck, self.last_cs = self.cpol, 1
        self.frames = []            # (mosi bytes, miso bytes) per CS frame
        self.out = 1

    def _start(self):
        self.k, self.shift, self.rx, self.tx, self.outb = 0, 0, [], [], None

    def _next_out(self):
        rx, i = self.rx, len(self.rx) - 1
        cmd = rx[0]
        if self.busy and cmd != 0x05:
            return None
        if cmd == 0x9F:
            return [0x4D, 0x40, 0x0C][i] if i < 3 else 0xFF
        if cmd == 0x05:
            return (1 if self.busy else 0) | (2 if self.wel else 0)
        if cmd == 0x03 and i >= 3:
            a = ((rx[1] << 16) | (rx[2] << 8) | rx[3]) % 4096
            return self.mem[(a + i - 3) % 4096]
        return None

    def _drive(self):
        b = self.outb
        self.out = 1 if b is None else (b >> (7 - self.k % 8)) & 1

    def _end(self):
        self.frames.append((bytes(self.rx), bytes(self.tx)))
        if not self.rx or self.busy:
            return
        cmd = self.rx[0]
        if cmd == 0x06:
            self.wel = True
        elif cmd == 0x02 and self.wel and len(self.rx) > 4:
            a = (self.rx[1] << 16) | (self.rx[2] << 8) | self.rx[3]
            for j, b in enumerate(self.rx[4:]):
                self.mem[(a & ~0xFF) | ((a + j) & 0xFF)] &= b
            self.busy = self.busy_cycles

    def step(self, pads):
        if self.busy:
            self.busy -= 1
            if not self.busy:
                self.wel = False
        cs, sck = (pads >> self.cs) & 1, (pads >> self.sck) & 1
        if self.last_cs and not cs:
            self._start()
            if self.cpha == 0:
                self._drive()
        elif not self.last_cs and cs:
            self._end()
            self.out = 1
        elif not cs and sck != self.last_sck:
            leading = sck != self.cpol
            if leading == (self.cpha == 0):          # sample edge
                self.shift = (self.shift << 1) | ((pads >> self.mosi) & 1)
                self.k += 1
                if self.k % 8 == 0:
                    self.rx.append(self.shift & 0xFF)
                    self.tx.append(0xFF if self.outb is None else self.outb)
                    self.shift = 0
                    self.outb = self._next_out()
            else:
                self._drive()
        self.last_cs, self.last_sck = cs, sck
        return self.out << self.miso


@pytest.mark.parametrize("mode", [0, 1, 2, 3])
@pytest.mark.parametrize("cs_by_port", [0, 1])
def test_spi_flash_iss(mode, cs_by_port):
    rng = random.Random(mode * 2 + cs_by_port)
    data = bytes(rng.randrange(256) for _ in range(20))
    addr = rng.randrange(16) * 256 + rng.randrange(0, 257 - len(data))   # inside one page
    p = Prog("spi_flash")
    for k, v in (("mode", mode), ("period", 8), ("cs_by_port", cs_by_port), ("addr", addr),
                 ("len", len(data))):
        p.set_word(k, v)
    p.set_bytes("data", data)
    m = p.m
    fl = IssFlash(mode)
    m.gpio_in = 1 << 8
    m.enable(1)
    for _ in range(100_000):
        m.step()
        m.gpio_in = fl.step(m.pad_val)
        if m.status[0] != 0:
            break
    assert m.status[0] == HALT_EBREAK
    assert p.word("done") == 0x600D
    assert p.bytes("jedec", 3) == bytes([0x4D, 0x40, 0x0C])
    assert p.word("sr_after_wren") == 2
    assert p.word("sr_first_poll") & 1 and p.word("polls") > 1 and p.word("sr_final") == 0
    assert p.word("match") == 1
    assert p.bytes("readback", len(data)) == data
    a = addr
    assert bytes(fl.mem[(a & ~0xFF) | ((a + j) & 0xFF)] for j in range(len(data))) == data
    cmds = [f[0][0] for f in fl.frames if f[0]]   # (an empty frame: CS# set high at start-up)
    assert cmds == [0x9F, 0x06, 0x05, 0x02, 0x05, 0x03]
