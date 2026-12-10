"""Tests for the CRC reference model (Plan 2, Task 7)."""
import binascii
import os
import random
import sys
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from metronome.crc import (CATALOG, CHECK_MESSAGE, Crc, bytes_to_bits,  # noqa: E402
                           crc_bits, mask, reflect)


@pytest.mark.parametrize("name", sorted(CATALOG))
def test_catalog_check_values(name):
    spec = CATALOG[name]
    assert spec.compute(CHECK_MESSAGE) == spec.check, \
        f"{name}: {spec.compute(CHECK_MESSAGE):#x} != {spec.check:#x}"


def test_crc32_matches_zlib():
    rng = random.Random(1)
    spec = CATALOG["CRC-32"]
    for n in range(0, 64):
        data = bytes(rng.randrange(256) for _ in range(n))
        assert spec.compute(data) == zlib.crc32(data)


def test_xmodem_matches_binascii():
    rng = random.Random(2)
    spec = CATALOG["CRC-16/XMODEM"]
    for n in range(0, 64):
        data = bytes(rng.randrange(256) for _ in range(n))
        assert spec.compute(data) == binascii.crc_hqx(data, 0)


def polydiv_crc(bits, w, poly):
    """Textbook definition, written independently: with init 0, the normal-form CRC is the
    remainder of M(x) * x^w divided by G(x) = x^w + poly (bits[0] is the highest term)."""
    g = (1 << w) | (poly & mask(w))
    r = 0
    for b in list(bits) + [0] * w:
        r = (r << 1) | b
        if r >> w & 1:
            r ^= g
    return r


def test_normal_mode_is_polynomial_division():
    rng = random.Random(3)
    for _ in range(500):
        w = rng.randint(1, 32)
        poly = rng.getrandbits(32)
        bits = [rng.getrandbits(1) for _ in range(rng.randint(0, 80))]
        assert crc_bits(bits, w, poly) == polydiv_crc(bits, w, poly)


def test_reflected_is_mirror_of_normal():
    """Reflected mode with the bits fed LSB-first equals the normal mode with the reversed
    bit stream mirrored: reflect(reflected_crc(bits, init)) == normal_crc(bits,
    reflect(init))."""
    rng = random.Random(4)
    for _ in range(500):
        w = rng.randint(1, 32)
        poly = rng.getrandbits(32)
        init = rng.getrandbits(w)
        bits = [rng.getrandbits(1) for _ in range(rng.randint(0, 80))]
        r = crc_bits(bits, w, poly, init, reflected=True)
        n = crc_bits(bits, w, poly, reflect(init, w), reflected=False)
        assert reflect(r, w) == n


def test_registers_and_masking():
    c = Crc()
    assert (c.cfg, c.poly, c.value) == (0, 0, 0)
    c.write_cfg(0x1FF)
    assert c.cfg == 0x1BF and c.feed == 3 and c.reflected and c.width == 32
    c.write_value(0xDEADBEEF)
    assert c.value == 0xDEADBEEF
    c.write_cfg(7)                              # width 8: value seen masked
    assert c.value == 0xEF
    c.write_cfg(31)          # the register itself was not cut, so widening shows it again
    assert c.value == 0xDEADBEEF                # (software writes VALUE after CFG)
    c.write_cfg(7)
    c.write_value(0x1234)                       # a write is masked to the current width
    c.write_cfg(31)
    assert c.value == 0x34
    c.write_cfg(3)
    c.write_value(0xFF)
    assert c.value == 0xF


def test_cycle_write_wins_over_bit():
    c = Crc()
    c.write_cfg(7)
    c.write_poly(0x07)
    c.write_value(0x80)
    c.cycle(value=0x12, bit=1)
    assert c.value == 0x12
    c.cycle(bit=1)                              # 0x12: top 0, fb=1 -> 0x24 ^ 0x07
    assert c.value == 0x23


def test_bit_order_helper():
    assert bytes_to_bits(b"\x01", lsb_first=True) == [1, 0, 0, 0, 0, 0, 0, 0]
    assert bytes_to_bits(b"\x01", lsb_first=False) == [0, 0, 0, 0, 0, 0, 0, 1]
