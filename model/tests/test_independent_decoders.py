"""Second opinions on the CAN and Ethernet drivers: two small decoders that work on the raw pad
levels and share no code with the drivers, with the models in test/models or with each other."""
import os
import struct
import sys
import zlib

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_protocols_iss import Prog  # noqa: E402


def number(bits):
    return int("".join(map(str, bits)), 2)


# ---- 10BASE-T: levels -> half-bits -> bytes -> Ethernet / IPv4 / UDP -------------------------
def test_ethernet_frames():
    p = Prog("eth_udp")
    for k, v in (("frames", 2), ("burst", 2), ("interval", 30_000), ("settle", 5_000),
                 ("link_cycles", 2_000)):
        p.set_word(k, v)
    m, line = p.m, []
    m.enable(1)
    while m.status[0] == 0 and len(line) < 400_000:
        m.step()
        line.append(m.pad_val & 3)                      # bit 0 = TD+, bit 1 = TD-
    runs, start = [], 0
    for i in range(1, len(line) + 1):
        if i == len(line) or line[i] != line[start]:
            runs.append((start, i - start, line[start]))
            start = i
    frames, pulses, i = [], 0, 0
    while i < len(runs):
        j = i
        while j < len(runs) and runs[j][2]:             # until both lines are low
            j += 1
        if j == i:
            i += 1
            continue
        if j - i == 1:                                  # one pulse on its own: a link pulse
            assert runs[i][1:] == (6, 1)
            pulses += 1
        else:
            frames.append(runs[i:j])
        i = j
    texts, end = [], None
    for f in frames:
        assert all(n % 3 == 0 and v in (1, 2) for _, n, v in f)     # 50 ns grid, always opposite
        first, last = f[0][0], f[-1][0] + f[-1][1]
        assert end is None or first - end >= 576        # 9.6 us
        end = last
        level = [v & 1 for _, n, v in f for _ in range(n)][1:-18:3]     # without the 300 ns end mark
        assert all(a != b for a, b in zip(level[::2], level[1::2]))     # an edge in every bit
        bits = level[1::2]
        b = bytes(sum(bits[8 * k + n] << n for n in range(8)) for k in range(len(bits) // 8))
        assert b[:8] == b"\x55" * 7 + b"\xd5"
        b = b[8:]
        assert zlib.crc32(b[:-4]).to_bytes(4, "little") == b[-4:]
        s = sum(struct.unpack(">10H", b[14:34]))
        assert b[12:14] == b"\x08\x00" and (s & 0xFFFF) + (s >> 16) == 0xFFFF
        udp = b[34:14 + struct.unpack(">H", b[16:18])[0]]
        assert struct.unpack(">H", udp[2:4])[0] == 5005
        texts.append(udp[8:].decode())
    assert texts == [f"Hello from Metronome, packet {n:04}" for n in (0, 0, 1, 1)]
    assert pulses > 10 and p.word("errors") == 0 and p.word("sent") == 4


# ---- CAN: levels -> bits -> without stuffing -> fields. It only adds the ACK bit ----------------
def length(d):
    """Bits up to the end of the CRC once the header is known, else 0."""
    if len(d) < 14:
        return 0
    head = 39 if d[13] else 19
    if len(d) < head:
        return 0
    remote = d[32] if d[13] else d[12]
    return head + (0 if remote else 8 * min(number(d[head - 4:head]), 8)) + 15


def unstuff(bits):
    """(frame up to the CRC, raw bits used) or None while it is incomplete."""
    d, run, last, skip = [], 0, None, False
    for i, x in enumerate(bits):
        if skip:
            assert x != last, "six equal bits"
            skip, last, run = False, x, 1
            if len(d) == length(d):
                return d, i + 1
            continue
        d.append(x)
        run = run + 1 if x == last else 1
        last, skip = x, run == 5
        if len(d) == length(d) and not skip:
            return d, i + 1
    return None


def crc15(bits):
    c = 0
    for x in bits:
        c = c << 1 & 0x7FFF ^ (0x4599 if (c >> 14) ^ x else 0)
    return c


@pytest.mark.parametrize("P", [480, 240, 120])
def test_can_frames(P):
    p = Prog("can_node")
    p.set_word("period", P)
    m, rxd, got = p.m, [1, 1], []
    sof, bits, ack = None, [], None
    m.enable(1)
    while m.status[0] == 0 and m.cycle < 400_000:
        m.gpio_in = rxd.pop(0) << 13                    # RXD uio[6]
        m.step()
        level = (m.pad_out_val >> 14) & 1 if m.pad_out_oe >> 7 & 1 else 1       # TXD uio[7]
        if sof is None:
            if level == 0:
                sof, bits, ack = m.cycle, [], None
        else:
            k, phase = divmod(m.cycle - sof, P)
            if k == ack:
                level = 0
            if phase == P // 2:
                bits.append(level)
                if ack is None and (r := unstuff(bits)):
                    d, used = r
                    ack = used + 1                      # after the CRC delimiter
            if ack is not None and k == ack + 9:
                head = 39 if d[13] else 19
                assert crc15(d[:-15]) == number(d[-15:]) and all(bits[ack + 1:])
                data = bytes(number(d[i:i + 8]) for i in range(head, len(d) - 15, 8))
                got.append((number(d[1:12] + (d[14:32] if d[13] else [])), data))
                sof = None
        rxd.append(level)
    assert got == [(0x123, bytes(range(1, 9))), (0x18DAF110, b"\x02\x10\x03")]
    assert p.word("done") == 0x600D and [p.word("tx_res", i) for i in (0, 1)] == [0, 0]
