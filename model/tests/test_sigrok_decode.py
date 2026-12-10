"""sigrok as an independent protocol checker (Plan 2, Task 1).

Hand-built UART/SPI/I2C waveforms (PinRecorder -> VCD) go through sigrok's own decoders and
must come back as exactly the bytes/events we put in. No RTL needed. Skips if sigrok-cli or its
uart/spi/i2c decoders are not installed (scripts/setup-tools.sh installs them).
"""
import os
import sys

import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..", "test")))

from sigrok_decode import (  # noqa: E402
    DecodeError, PinRecorder, decode_i2c, decode_spi, decode_uart, sigrok_available,
)

needs_sigrok = pytest.mark.skipif(not sigrok_available(),
                                reason="sigrok-cli with uart/spi/i2c decoders not installed")


# ---------------------------------------------------------------- waveform builders

def uart_frames(rec, name, data, P, t0=20, gap=0, msb_first=False, bad_stop=()):
    """8N1 frames on `name` starting at cycle t0 (line idles high from cycle 0, which the
    caller records when several lines share a recorder). Returns (end cycle, data-bit starts)."""
    t = t0
    if not rec.names:
        rec.record(0, {name: 1})
    starts = []
    for i, b in enumerate(data):
        bits = [(b >> k) & 1 for k in range(8)]
        if msb_first:
            bits.reverse()
        rec.record(t, {name: 0})
        starts.append(t + P)
        for k, bit in enumerate(bits):
            rec.record(t + (k + 1) * P, {name: bit})
        rec.record(t + 9 * P, {name: 0 if i in bad_stop else 1})
        t += 10 * P
        rec.record(t, {name: 1})
        t += gap
    return t, starts


def spi_transfer(rec, t, mode, H, mosi_bytes, miso_bytes, names=("cs", "sck", "mosi", "miso")):
    """One CS-framed transfer, MSB first, half clock period H cycles. Returns end cycle."""
    cs, sck, mosi, miso = names
    cpol, cpha = mode >> 1, mode & 1
    rec.record(t, {cs: 1, sck: cpol})
    t += H
    rec.record(t, {cs: 0})
    for mo, mi in zip(mosi_bytes, miso_bytes):
        for k in range(7, -1, -1):
            d = {mosi: (mo >> k) & 1, miso: (mi >> k) & 1}
            if cpha == 0:      # data set up before the leading (sampling) edge
                rec.record(t, d)
                t += H
                rec.record(t, {sck: 1 - cpol})
                t += H
                rec.record(t, {sck: cpol})
            else:              # data changes on the leading edge, sampled on the trailing one
                rec.record(t, {sck: 1 - cpol, **d})
                t += H
                rec.record(t, {sck: cpol})
                t += H
    t += H
    rec.record(t, {cs: 1})
    return t + 2 * H


class I2cBus:
    """Builds an I2C waveform (resolved open-drain levels) with quarter-bit spacing Q."""

    def __init__(self, rec, Q=5):
        self.rec, self.Q, self.t = rec, Q, 0
        rec.record(0, {"scl": 1, "sda": 1})
        self.t = 4 * Q

    def _set(self, **v):
        self.rec.record(self.t, v)
        self.t += self.Q

    def start(self):        # also repeated start (SCL is low after a bit)
        self._set(sda=1)
        self._set(scl=1)
        self._set(sda=0)
        self._set(scl=0)

    def stop(self):
        self._set(sda=0)
        self._set(scl=1)
        self._set(sda=1)
        self.t += 2 * self.Q

    def bit(self, b):
        self._set(sda=b)
        self._set(scl=1)
        self.t += self.Q
        self._set(scl=0)

    def byte(self, v, ack):
        for k in range(7, -1, -1):
            self.bit((v >> k) & 1)
        self.bit(0 if ack else 1)


def uart_bytes(res, line):
    return [b.value for b in res[line]]


# ---------------------------------------------------------------- UART

@needs_sigrok
@pytest.mark.parametrize("P", [4, 7, 10, 87, 868, 2500])
@pytest.mark.parametrize("msb_first", [False, True])
def test_uart_bytes_at_baud_periods(tmp_path, P, msb_first):
    data = [0x00, 0xFF, 0x55, 0xAA, 0x41, 0x80, 0x01, 0x7E]
    rec = PinRecorder()
    end, starts = uart_frames(rec, "tx", data, P, msb_first=msb_first)
    vcd = rec.write_vcd(tmp_path / "u.vcd", end_cycle=end + 3 * P)
    res = decode_uart(vcd, tx="tx", bit_cycles=P,
                      bit_order="msb-first" if msb_first else "lsb-first")
    assert uart_bytes(res, "tx") == data
    assert all(abs(b.start - s) <= 1 for b, s in zip(res["tx"], starts))


@needs_sigrok
def test_uart_two_directions_and_baud_in_hz(tmp_path):
    # 100 MHz clock, 1 Mbaud -> 100 cycles per bit; rx and tx carry different bytes.
    rec = PinRecorder(clock_period_ns=10)
    end1, _ = uart_frames(rec, "pin_tx", b"Hello", 100)
    rec2 = PinRecorder(clock_period_ns=10)  # build rx separately (its cycles overlap tx's)
    end2, _ = uart_frames(rec2, "pin_rx", b"World!", 100, t0=37, gap=250)
    merged = sorted([(c, "pin_tx", v) for c, v in rec.changes("pin_tx")]
                    + [(c, "pin_rx", v) for c, v in rec2.changes("pin_rx")])
    rec = PinRecorder(clock_period_ns=10)
    for c, n, v in merged:
        rec.record(c, {n: v})
    vcd = rec.write_vcd(tmp_path / "u2.vcd", end_cycle=max(end1, end2) + 300)
    res = decode_uart(vcd, rx="pin_rx", tx="pin_tx", baud=1_000_000)
    assert bytes(uart_bytes(res, "tx")) == b"Hello"
    assert bytes(uart_bytes(res, "rx")) == b"World!"


@needs_sigrok
def test_uart_odd_clock_period(tmp_path):
    # 48 MHz clock (20.833.. ns, written as ps) and 115200 baud (~416.67 cycles per bit).
    rec = PinRecorder(clock_period_ns=20.8333)
    end, _ = uart_frames(rec, "tx", b"\x12\x34\xc3", 417)
    vcd = rec.write_vcd(tmp_path / "u3.vcd", end_cycle=end + 1000)
    assert "$timescale 20833300 fs $end" in open(vcd).read()
    assert uart_bytes(decode_uart(vcd, tx="tx", baud=115200), "tx") == [0x12, 0x34, 0xC3]


@needs_sigrok
def test_uart_frame_error_is_reported(tmp_path):
    rec = PinRecorder()
    end, _ = uart_frames(rec, "tx", [0x11, 0x22, 0x33], 10, gap=30, bad_stop={1})
    vcd = rec.write_vcd(tmp_path / "bad.vcd", end_cycle=end + 50)
    with pytest.raises(DecodeError, match="(?i)frame"):
        decode_uart(vcd, tx="tx", bit_cycles=10)
    # Non-strict still returns the data bytes.
    assert uart_bytes(decode_uart(vcd, tx="tx", bit_cycles=10, strict=False), "tx")[0] == 0x11


@needs_sigrok
def test_uart_wrong_baud_does_not_match(tmp_path):
    """Guards against a checker that always agrees: the wrong bit time must not decode."""
    rec = PinRecorder()
    data = [0x41, 0x42, 0x43]
    end, _ = uart_frames(rec, "tx", data, 20)
    vcd = rec.write_vcd(tmp_path / "w.vcd", end_cycle=end + 100)
    got = uart_bytes(decode_uart(vcd, tx="tx", bit_cycles=13, strict=False), "tx")
    assert got != data


# ---------------------------------------------------------------- SPI

@needs_sigrok
@pytest.mark.parametrize("mode", [0, 1, 2, 3])
@pytest.mark.parametrize("H", [1, 3, 10])
def test_spi_modes(tmp_path, mode, H):
    t1 = ([0x9F, 0x00, 0x00, 0x00], [0xFF, 0xEF, 0x40, 0x18])   # JEDEC read ID
    t2 = ([0x03, 0x12, 0x34, 0xA5, 0x5A], [0x00, 0x01, 0x80, 0xC3, 0x3C])
    rec = PinRecorder()
    t = spi_transfer(rec, 0, mode, H, *t1)
    t = spi_transfer(rec, t, mode, H, *t2)
    vcd = rec.write_vcd(tmp_path / "s.vcd", end_cycle=t + 5)
    got = decode_spi(vcd, clk="sck", mosi="mosi", miso="miso", cs="cs", mode=mode)
    assert [[(w.mosi, w.miso) for w in tr] for tr in got] == \
        [list(zip(*t1)), list(zip(*t2))]


@needs_sigrok
def test_spi_wrong_mode_does_not_match(tmp_path):
    rec = PinRecorder()
    t = spi_transfer(rec, 0, 0, 4, [0x96, 0x3C], [0x5A, 0xF0])
    vcd = rec.write_vcd(tmp_path / "s.vcd", end_cycle=t + 5)
    got = decode_spi(vcd, clk="sck", mosi="mosi", miso="miso", cs="cs", mode=1, strict=False)
    assert [[(w.mosi, w.miso) for w in tr] for tr in got] != [[(0x96, 0x5A), (0x3C, 0xF0)]]


@needs_sigrok
def test_spi_mosi_only_lsb_first_no_cs(tmp_path):
    rec = PinRecorder()
    data = [0x01, 0x80, 0xF0]
    rec.record(0, {"sck": 0, "mosi": 0})
    t = 2
    for b in data:
        for k in range(8):                       # LSB first, mode 0
            rec.record(t, {"mosi": (b >> k) & 1})
            rec.record(t + 2, {"sck": 1})
            rec.record(t + 4, {"sck": 0})
            t += 4
    vcd = rec.write_vcd(tmp_path / "s.vcd", end_cycle=t + 4)
    got = decode_spi(vcd, clk="sck", mosi="mosi", bitorder="lsb-first")
    assert [w.mosi for w in got[0]] == data and all(w.miso is None for w in got[0])


# ---------------------------------------------------------------- I2C

@needs_sigrok
@pytest.mark.parametrize("Q", [2, 25, 125])     # 125 cycles/quarter @100 MHz = 200 kHz-ish
def test_i2c_write_then_read_with_repeated_start(tmp_path, Q):
    rec = PinRecorder()
    bus = I2cBus(rec, Q)
    # Write register pointer 0x10 then data 0xA5 to device 0x50.
    bus.start(); bus.byte(0x50 << 1, ack=True); bus.byte(0x10, ack=True); bus.byte(0xA5, ack=True)
    # Repeated start, read two bytes; controller ACKs the first, NACKs the last.
    bus.start(); bus.byte(0x50 << 1 | 1, ack=True)
    bus.byte(0x3C, ack=True); bus.byte(0xC3, ack=False)
    bus.stop()
    # Second transaction: address nobody answers (NACK), then stop.
    bus.start(); bus.byte(0x23 << 1, ack=False); bus.stop()
    vcd = rec.write_vcd(tmp_path / "i.vcd", end_cycle=bus.t + 4 * Q)
    got = [(e.kind, e.value) for e in decode_i2c(vcd, scl="scl", sda="sda")]
    assert got == [
        ("start", None), ("address-write", 0x50), ("ack", None),
        ("data-write", 0x10), ("ack", None), ("data-write", 0xA5), ("ack", None),
        ("repeat-start", None), ("address-read", 0x50), ("ack", None),
        ("data-read", 0x3C), ("ack", None), ("data-read", 0xC3), ("nack", None),
        ("stop", None),
        ("start", None), ("address-write", 0x23), ("nack", None), ("stop", None),
    ]


@needs_sigrok
def test_i2c_event_times_are_cycles(tmp_path):
    rec = PinRecorder()
    bus = I2cBus(rec, 10)
    bus.start()
    t_start = bus.t - 2 * bus.Q           # the SDA fall while SCL is high
    bus.byte(0x42 << 1, ack=True)
    bus.stop()
    t_stop = bus.t - 3 * bus.Q            # the SDA rise while SCL is high
    vcd = rec.write_vcd(tmp_path / "i.vcd", end_cycle=bus.t + 20)
    ev = decode_i2c(vcd, scl="scl", sda="sda")
    assert ev[0].kind == "start" and ev[0].start == t_start
    assert (ev[1].kind, ev[1].value) == ("address-write", 0x42)
    assert ev[-1].kind == "stop" and ev[-1].start == t_stop


# ---------------------------------------------------------------- PinRecorder

def test_vcd_has_only_changes_and_timescale(tmp_path):
    rec = PinRecorder(clock_period_ns=10)
    for c in range(10):
        rec.record(c, {"a": c >= 3, "b": 0})
    vcd = open(rec.write_vcd(tmp_path / "r.vcd")).read()
    assert "$timescale 10 ns $end" in vcd
    body = vcd.split("$enddefinitions $end\n")[1].split()
    assert body == ["#0", "0!", "0\"", "#3", "1!", "#10"]
    assert rec.value("a", 2) == "0" and rec.value("a", 3) == "1"
    with pytest.raises(ValueError):
        rec.record(5, {"a": 0})
