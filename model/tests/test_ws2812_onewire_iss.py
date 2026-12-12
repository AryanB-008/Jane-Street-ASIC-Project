"""WS2812 and 1-Wire C drivers (sw/lib/ws2812.c, onewire.c) on the ISS, against the same
device models the RTL tests use (test/models/ws2812.py, onewire.py), stepped once per cycle
on the ISS pins. The RTL versions, with sigrok, are test/test_ws2812.py, test/test_onewire.py."""
import os
import random
import sys

import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "..", "test"))

from test_protocols_iss import Prog  # noqa: E402
from metronome.iss import HALT_EBREAK  # noqa: E402
from models.ws2812 import Ws2812Chain  # noqa: E402
from models.onewire import Ds18b20, crc8, make_rom  # noqa: E402

UO4 = 4
UIO5 = 12


def run_ws(n_leds, frames, colours, period=25, reset=4800, max_cycles=400_000):
    p = Prog("ws2812_chain")
    for k, v in (("n_leds", n_leds), ("frames", frames), ("period", period),
                 ("reset_cycles", reset)):
        p.set_word(k, v)
    for f in range(frames):
        for i in range(n_leds):
            p.set_word("rgb", colours[f][i], index=16 * f + i)
    m = p.m
    chain = Ws2812Chain(n_leds)
    m.enable(1)
    edges, last = [], 0
    for c in range(max_cycles):
        m.step()
        v = (m.pad_val >> UO4) & 1
        if v != last:
            edges.append((c, v))
            chain.on_edge(c, v)
            last = v
        if m.status[0] != 0:
            break
    chain.finish(c)
    assert m.status[0] == HALT_EBREAK and p.word("done") == 1
    return p, chain, edges


def rgb_tuple(c):
    return ((c >> 16) & 0xFF, (c >> 8) & 0xFF, c & 0xFF)


@pytest.mark.parametrize("n_leds,frames", [(5, 2), (16, 3), (1, 1)])
def test_ws2812_iss(n_leds, frames):
    rng = random.Random(n_leds * 10 + frames)
    colours = [[rng.randrange(1 << 24) for _ in range(n_leds)] for _ in range(frames)]
    p, chain, edges = run_ws(n_leds, frames, colours)
    assert [p.word("res", f) for f in range(frames)] == [0] * frames
    assert not chain.errors, chain.errors[:5]
    assert chain.latched == [[rgb_tuple(c) for c in fr] for fr in colours]
    # exact cycles: every bit of a frame 75 cycles apart, high 25 or 50 cycles, from t_start
    for f, bits in enumerate(chain.bits):
        t0 = p.word("t_start", f)
        assert [b[0] for b in bits] == [t0 + 75 * i for i in range(24 * n_leds)]
        assert all(b[1] == (50 if b[3] else 25) for b in bits)
    for a, b in zip(chain.bits, chain.bits[1:]):          # reset low time between frames
        assert b[0][0] - (a[-1][0] + a[-1][1]) >= 4800


def test_ws2812_underrun_detected_iss():
    """period 2 (bit = 6 cycles, a byte = 48 cycles): the CPU cannot keep the FIFO fed, the
    driver must say so."""
    colours = [[0x123456] * 16]
    p, chain, edges = run_ws(16, 1, colours, period=2, reset=200)
    assert p.word("res", 0) == 0xFFFF_FFFF          # WS2812_ERR_UNDERRUN


# ------------------------------------------------------------------------------- 1-Wire

def run_ow(dev, max_cycles=3_000_000):
    p = Prog("onewire_ds18b20")
    m = p.m
    m.gpio_in = 1 << UIO5
    m.enable(1)
    line, pad_low_edges = 1, []
    dev.now = 0
    for c in range(max_cycles):
        m.step()
        chip = bool((m.pad_oe >> 5) & 1) and not (m.pad_val >> UIO5) & 1
        if (m.pad_oe >> 5) & 1 and (m.pad_val >> UIO5) & 1:
            raise AssertionError(f"cycle {c}: pad drives 1 (not open-drain)")
        dev.advance(c)
        new = 0 if (chip or dev.pull) else 1
        if new != dev.line:
            dev.on_edge(c, new)
            new = 0 if (chip or dev.pull) else 1
        if new != line:
            pad_low_edges.append((c, new, int(chip)))
            line = new
        m.gpio_in = line << UIO5
        if m.status[0] != 0:
            break
    assert m.status[0] == HALT_EBREAK and p.word("done") == 1
    return p, pad_low_edges


def s32(v):
    return v - (1 << 32) if v & 0x8000_0000 else v


@pytest.mark.parametrize("pdh,pdl", [(30, 120), (15, 60), (60, 240)])
def test_onewire_ds18b20_iss(pdh, pdl):
    rom = make_rom(serial=0x0000_8BAD_F00D + pdh)
    dev = Ds18b20(rom=rom, pdh_us=pdh, pdl_us=pdl, conv_us=1000, temp_c16=0xFF5E)  # -10.125 C
    p, edges = run_ow(dev)
    assert not dev.errors, dev.errors[:5]
    res = {k: s32(p.word(k)) for k in ("res_rom", "res_write", "res_convert", "res_scratch",
                                       "res_wrong", "polls")}
    assert res["res_rom"] == 0 and res["res_write"] == 0 and res["res_convert"] == 0
    assert res["res_scratch"] == 0
    assert res["res_wrong"] == -4                   # nobody answered: CRC of 0xFF... fails
    assert p.bytes("rom", 8) == rom
    sp = bytes([0x5E, 0xFF, 0x4B, 0x46, 0x7F, 0xFF, 0x0C, 0x10])
    assert p.bytes("scratch", 9) == sp + bytes([crc8(sp)])
    assert p.bytes("wrong", 9) == b"\xff" * 9
    assert p.word("crc_rom_sw") == p.word("crc_rom_hw") == rom[7]
    assert p.word("crc_sp_sw") == p.word("crc_sp_hw") == crc8(sp)
    assert res["polls"] >= 10                       # 1 ms conversion / 70 us slots
    # presence measured by the port's watcher: exact edges of the device's pulse (this loop
    # hands the line to the chip one cycle after the pads change: +1)
    rel = p.word("release")
    assert p.word("pd_fall") - rel == dev.cyc(pdh) + 1
    assert p.word("pd_rise") - p.word("pd_fall") == dev.cyc(pdl)
    log = [e for e in dev.log if e[0] != "convert_done"]
    assert log == [("reset", True), ("rom", 0x33),
                   ("reset", True), ("rom", 0x55), ("match", True), ("func", 0x4E),
                   ("write_sp", (0x4B, 0x46, 0x7F)),
                   ("reset", True), ("rom", 0xCC), ("func", 0x44),
                   ("reset", True), ("rom", 0x55), ("match", True), ("func", 0xBE),
                   ("reset", True), ("rom", 0x55), ("match", False)]


def test_onewire_no_device_iss():
    dev = Ds18b20(present=False)
    p, edges = run_ow(dev, max_cycles=400_000)
    assert s32(p.word("res_rom")) == -1              # OW_NO_DEVICE
    assert s32(p.word("res_scratch")) == -1


# ------------------------------------------------------------- negative controls (models)

def test_ws2812_model_rejects_bad_timing_iss():
    """period 34 cycles: T0H = 0.567 us, T1H = 1.133 us, bit 1.7 us: out of tolerance; the
    chain model must flag it (shows its timing checks are live)."""
    p, chain, edges = run_ws(2, 1, [[0x0F0F0F, 0xF0F0F0]], period=34)
    assert any("neither T0H nor T1H" in e[1] for e in chain.errors)


def test_onewire_model_rejects_short_write0_iss():
    """q = 200 cycles: write-0 low for 13 x 3.33 = 43 us, shorter than the device's 15..60 us
    sampling window: the model must flag it."""
    dev = Ds18b20(conv_us=200)
    pr = Prog("onewire_ds18b20")
    pr.set_word("q", 200)
    m = pr.m
    m.gpio_in = 1 << UIO5
    m.enable(1)
    for c in range(400_000):
        m.step()
        chip = bool((m.pad_oe >> 5) & 1) and not (m.pad_val >> UIO5) & 1
        dev.advance(c)
        new = 0 if (chip or dev.pull) else 1
        if new != dev.line:
            dev.on_edge(c, new)
            new = 0 if (chip or dev.pull) else 1
        m.gpio_in = new << UIO5
        if any("not stable" in e[1] for e in dev.errors):
            break
    assert any("not stable" in e[1] for e in dev.errors)
