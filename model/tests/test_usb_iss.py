"""The USB low-speed device (sw/lib/usb_ls.c, sw/examples/usb_keyboard.c) on the ISS, plugged
into a host model written from the USB specification (test/models/usb_host.py). The host checks
every edge, end of packet, CRC and turnaround of the device. The chip-level version, with
sigrok's USB decoders, is test/test_usb.py."""
import os
import random
import sys

import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "..", "test"))

from test_protocols_iss import Prog  # noqa: E402
from metronome.iss import RUNNING  # noqa: E402
from models.usb_host import (  # noqa: E402
    ACK, DATA0, DATA1, IN, NAK, OUT, SETUP, UsbHost, control_in, control_out, crc16, data_packet,
    enumerate_device, levels, linux_plug_in, token, tx_in, windows_plug_in)

DP, DM = 7, 8           # GPIO numbers of uio[0] (D+), uio[1] (D-)
KEYS = {0x2C: " ", 0x28: "\n", **{4 + i: chr(97 + i) for i in range(26)}}
KEEPALIVE = [(0, 0), (0, 0), (0, 1)]
DEVICE = bytes.fromhex("120110010000000809120100000101020001")


def plug_in(script, text=b"ab\n", max_cycles=900_000, **host):
    p = Prog("usb_keyboard")
    p.set_bytes("text", text + b"\0")
    m = p.m
    m.enable(1)
    h = UsbHost(**host)

    def whole():
        yield ("idle", 700)                     # the program sets up its ports
        return (yield from script)
    h.start(whole())
    bus = [(0, 1)] * 2                          # the chip's two-stage input synchronizer
    while not h.done:
        assert h.t < max_cycles, "host script did not finish"
        dp, dm = bus.pop(0)
        m.gpio_in = dp << DP | dm << DM
        m.step()
        bus.append(h.tick((m.pad_out_val >> DP) & 1, (m.pad_out_val >> DM) & 1, m.pad_out_oe & 3))
    assert m.status[:3] == [RUNNING] * 3
    assert not h.errors, h.errors[:5]
    assert h.replies and 2.0 <= min(h.replies) and max(h.replies) <= 7.5, (min(h.replies), max(h.replies))
    for i, port in enumerate(m.ports.ports):
        assert not port.rx_overflow
        # after a damaged packet the driver empties the transmit queues with a START_AT in the past
        assert not port.late or (i >= 2 and p.word("usb_errors"))
    return p, h


def read_keys(n, addr=5):
    """Poll endpoint 1 like the PC's keyboard driver; n key-down/key-up pairs -> text."""
    out, pid = "", DATA0
    for _ in range(n):
        for down in (1, 0):
            r = yield from tx_in(addr, 1, pid)
            pid ^= DATA0 ^ DATA1
            assert len(r) == 8 and bool(r[2]) == bool(down) and not any(r[3:])
            if down:
                out += KEYS[r[2]]
    return out


def short_enumeration(addr=5):
    yield ("reset", 20)
    yield ("idle", 200)
    assert (yield from control_out(0, 0x00, 5, addr, 0)) == "ack"
    yield ("idle", 300)
    assert (yield from control_in(addr, 0x80, 6, 0x0100, 0, 18)) == DEVICE
    assert (yield from control_out(addr, 0x00, 9, 1, 0)) == "ack"


def test_tables():
    """The driver's constant tables, worked out again from the rules."""
    p = Prog("usb_keyboard")
    dm = b"".join(w.to_bytes(4, "little") for w in p.m.dmem)
    unstuff = []
    for i in range(128):
        ones, out, n, removed = i >> 4, 0, 0, 0
        for k in range(4):
            bit = 1 - (i >> k & 1)
            if ones == 6 and not bit:
                ones, removed = 0, 0x80
                continue
            out |= bit << n
            n += 1
            ones = 7 if ones >= 6 else ones + 1 if bit else 0
        unstuff.append(removed | ones << 4 | out)
    sync_end = []
    for x in range(15):
        first = next(k for k in range(4) if not x >> k & 1)
        after = [1 - (x >> k & 1) for k in range(first + 1, 4)]
        sync_end.append(len(after) << 4 | sum(b << i for i, b in enumerate(after)))
    crc = []
    for i in range(256):
        for _ in range(8):
            i = i >> 1 ^ (0xA001 if i & 1 else 0)
        crc.append(i)
    want = bytes(unstuff) + bytes(sync_end) + b"\0" + b"".join(c.to_bytes(2, "little") for c in crc)
    assert dm.count(want) == 1


@pytest.mark.parametrize("gap", [2.0, 3.3])
def test_full_enumeration(gap):
    p, h = plug_in(enumerate_device(), gap=gap)
    r = h.result
    cfg = bytes.fromhex("090222000101008019090400000103010100092111010001223f000705810308000a")
    assert r["dev8"] == DEVICE[:8] and r["device"] == DEVICE
    assert r["cfg9"] == cfg[:9] and r["config"] == cfg
    assert r["langs"] == b"\x04\x03\x09\x04"
    assert r["maker"][2:].decode("utf-16le") == "Metronome"
    assert r["product"][2:].decode("utf-16le") == "Keyboard"
    assert r["qualifier"] == "stall"
    assert r["set_address"] == r["set_config"] == r["set_idle"] == r["leds"] == "ack"
    assert len(r["report"]) == 63 and r["report"][-1] == 0xC0
    assert p.word("usb_out_byte") == 2 and p.word("usb_address") == 5
    assert p.word("usb_configured") == 1 and p.word("usb_resets") == 1 and p.word("usb_errors") == 0


@pytest.mark.parametrize("clock,seed", [(1.0, 1), (0.9975, 2), (1.0025, 3), (0.9995, 4), (1.0005, 5)])
def test_typing_with_clock_error_and_jitter(clock, seed):
    """Host clock off by up to 0.25% (a real one: 0.05%), every edge up to 25 ns early or late,
    random spacing and phase."""
    rng = random.Random(seed)

    def script():
        yield from short_enumeration()
        return (yield from read_keys(3))
    _, h = plug_in(script(), clock=clock, gap=rng.uniform(2.0, 6.0), phase=rng.random(),
                   jitter=lambda: rng.uniform(-1.5, 1.5))
    assert h.result == "ab\n"


def test_damaged_packets_are_ignored():
    """No answer to anything damaged or not for us; the repeat then works."""
    setup = bytes([0x80, 6, 0, 1, 0, 0, 18, 0])

    def silent(*packets):
        for x in packets:
            yield ("tx", x)
        assert (yield ("rx", 18)) is None, "answered a packet it must ignore"

    def script():
        yield from short_enumeration()
        good, tok = data_packet(DATA0, setup), token(SETUP, 5, 0)
        for bit in (3, 30, 70, 79):                             # one bit wrong in the data packet
            bad = bytearray(good)
            bad[1 + bit // 8] ^= 1 << bit % 8
            yield from silent(tok, bytes(bad))
        yield from silent(tok, good[:-3] + crc16(setup).to_bytes(2, "little"))      # too short
        for t in (token(SETUP, 6, 0), token(SETUP, 5, 2), bytes([SETUP, tok[1], tok[2] ^ 0x80])):
            yield from silent(t, good)                          # other address/endpoint, bad CRC-5
        for t in (token(IN, 6, 0), token(IN, 5, 2), token(IN, 4, 1)):
            yield from silent(t)
        yield from silent(bytes([IN]) + bytes([token(IN, 5, 1)[1], token(IN, 5, 1)[2] ^ 0x10]))
        lv = levels(data_packet(DATA0, b"\xff" * 8), stuff=False)       # stuffing left out
        yield from silent(tok, lv)
        yield from silent(good)                                 # data without a token
        yield ("tx", KEEPALIVE)
        yield from silent(bytes([0x3C]) + b"\x00" * 20)         # longer than any packet
        yield ("idle", 40)
        return (yield from control_in(5, 0x80, 6, 0x0100, 0, 18))
    p, h = plug_in(script())
    assert h.result == DEVICE
    assert p.word("usb_errors") == 8            # 6 data packets, IN to endpoint 2, IN with bad CRC-5


def test_lost_handshakes_and_keepalives():
    """An ACK that never arrives: the device sends the same data again with the same toggle, and
    takes a repeated OUT packet only once."""
    def script():
        yield from short_enumeration()
        first = yield from tx_in(5, 1, DATA0, ack=False)
        yield ("tx", KEEPALIVE)
        yield ("idle", 60)
        again = yield from tx_in(5, 1, DATA0, ack=False)
        assert first == again and KEYS[first[2]] == "a"
        up = None
        assert (yield from tx_in(5, 1, DATA0)) == first
        up = yield from tx_in(5, 1, DATA1)
        assert not any(up)
        # SET_REPORT whose data packet is sent twice (the host missed the ACK)
        yield ("tx", token(SETUP, 5, 0))
        yield ("tx", data_packet(DATA0, bytes([0x21, 9, 0, 2, 0, 0, 1, 0])))
        assert (yield ("rx", 18)) == bytes([ACK])
        for value in (b"\x05", b"\x07"):                        # the second one must not count
            yield ("tx", token(OUT, 5, 0))
            yield ("tx", data_packet(DATA1, value))
            assert (yield ("rx", 18)) == bytes([ACK])
        assert (yield from tx_in(5, 0, DATA1)) == b""
    p, _ = plug_in(script())
    assert p.word("usb_out_byte") == 5


def test_new_setup_and_reset_in_the_middle():
    """The host gives a request up and starts another; then a bus reset; then all over again."""
    def script():
        yield from short_enumeration()
        yield ("tx", token(SETUP, 5, 0))
        yield ("tx", data_packet(DATA0, bytes([0x80, 6, 0, 2, 0, 0, 255, 0])))
        assert (yield ("rx", 18)) == bytes([ACK])
        yield from tx_in(5, 0, DATA1)                           # only the first 8 bytes
        assert (yield from control_in(5, 0x80, 8, 0, 0, 1)) == b"\x01"
        yield ("reset", 20)
        yield ("idle", 200)
        yield ("tx", token(IN, 5, 0))
        assert (yield ("rx", 18)) is None                       # it has no address any more
        yield from short_enumeration(addr=99)
        yield ("tx", token(IN, 99, 0))
        assert (yield ("rx", 18)) == bytes([NAK])
        return (yield from read_keys(3, addr=99))
    p, h = plug_in(script(), max_cycles=1_300_000)
    assert h.result == "ab\n" and p.word("usb_resets") == 3


@pytest.mark.parametrize("system,addr", [(linux_plug_in, 7), (windows_plug_in, 3)])
def test_operating_system_order(system, addr):
    """The order Linux and Windows use, with a keep-alive every millisecond, then typing."""
    def script():
        r = yield from system(addr)
        r["text"] = yield from read_keys(2, addr)
        return r
    p, h = plug_in(script(), text=b"ok", frame=60_000, gap=2.7, max_cycles=1_500_000)
    r = h.result
    assert h.keepalives >= 5
    assert r["device"] == DEVICE and r["first"][:8] == DEVICE[:8] and r["text"] == "ok"
    assert r["set_address"] == r["set_config"] == r["set_idle"] == r["leds"] == "ack"
    assert len(r["config"]) == 34 and len(r["report"]) == 63
    assert r.get("os_string", "stall") == r.get("qualifier", "stall") == "stall"
    assert r.get("status", b"\0\0") == b"\0\0"
    assert p.word("usb_resets") == 2 and p.word("usb_errors") == 0
