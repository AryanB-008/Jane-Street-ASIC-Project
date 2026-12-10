"""Timed-port rules in the ISS (Plan 2, Task 2): exact cycles of every pin edge."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from metronome.enc import *  # noqa: E402,F403
from metronome.iss import Machine, HALT_EBREAK  # noqa: E402
from metronome import ports as P  # noqa: E402

BASE = 0x2000_1000
R_PORT = 9          # x9 = port 0 base


def prog(*items):
    out = []
    for it in items:
        out.extend(it if isinstance(it, list) else [it])
    return out


def cfg(out=31, inp=31, clk=31, lsb=0, idle=0, clk_en=0, cpol=0, cpha=0, od=0, en=1):
    return (out | inp << 5 | clk << 10 | lsb << 15 | idle << 16 | clk_en << 17 | cpol << 18 |
            cpha << 19 | od << 20 | en << 31)


def setreg(off, value, port=0, base_reg=R_PORT):
    """Words that store `value` to port register `off` (uses x10 as scratch)."""
    return li(10, value) + [sw(10, base_reg, off + 0x100 * port)]


RETIRES = []


def run(words, cycles, inputs=None):
    """Run thread 0; returns (machine, list of (now, pad_val, pad_oe) per cycle).
    inputs: dict cycle -> gpio_in value applied from that cycle on."""
    RETIRES.clear()
    m = Machine()
    m.load_imem(prog(li(R_PORT, BASE), words, EBREAK))
    m.enable(1)
    trace = []
    for _ in range(cycles):
        if inputs and m.cycle in inputs:
            m.gpio_in = inputs[m.cycle]
        now = m.now
        RETIRES.extend(m.step())
        trace.append((now, m.pad_val, m.pad_oe))
    return m, trace


def edges(trace, bit):
    """Cycles (NOW) where pad `bit` changes, and the new level."""
    out, last = [], None
    for now, val, _ in trace:
        v = (val >> bit) & 1
        if last is not None and v != last:
            out.append((now, v))
        last = v
    return out


def level_at(trace, now, bit):
    return next((v >> bit) & 1 for n, v, _ in trace if n == now)


# ------------------------------------------------------------------------- OUT_AT
def test_out_at_exact_cycle_and_late():
    m, tr = run(prog(setreg(P.CFG, cfg(out=0)), setreg(P.OUT_VAL, 1), setreg(P.OUT_AT, 300),
                     setreg(P.OUT_VAL, 0), setreg(P.OUT_AT, 10)), 600)
    e = edges(tr, 0)
    assert e[0] == (300, 1)                   # exactly at NOW == 300
    # second OUT_AT (T=10, long past): applies the cycle after its store commits, LATE set
    assert len(e) == 2 and e[1][1] == 0 and e[1][0] > 300
    assert m.ports.ports[0].late == 1


def test_out_at_blocks_while_pending():
    # the second OUT_AT waits (replays) until the first has fired, then is on time
    m, tr = run(prog(setreg(P.CFG, cfg(out=0)), setreg(P.OUT_VAL, 1), setreg(P.OUT_AT, 200),
                     setreg(P.OUT_VAL, 0), setreg(P.OUT_AT, 260), addi(5, 0, 1)), 400)
    assert edges(tr, 0) == [(200, 1), (260, 0)]
    assert m.ports.ports[0].late == 0 and m.regs[0][5] == 1
    # one cycle apart is too close for one thread: the second commits after 201 -> LATE
    m, tr = run(prog(setreg(P.CFG, cfg(out=0)), setreg(P.OUT_VAL, 1), setreg(P.OUT_AT, 200),
                     setreg(P.OUT_VAL, 0), setreg(P.OUT_AT, 201)), 400)
    e = edges(tr, 0)
    assert e[0] == (200, 1) and e[1][1] == 0 and e[1][0] > 201
    assert m.ports.ports[0].late == 1


# ------------------------------------------------------------------------- shifting
@pytest.mark.parametrize("lsb", [0, 1])
def test_bit_timing(lsb):
    Pd, w, word = 10, 8, 0xA5
    m, tr = run(prog(setreg(P.PERIOD, Pd), setreg(P.WIDTH, w), setreg(P.CFG, cfg(out=0, lsb=lsb)),
                     setreg(P.START_AT, 400), setreg(P.TX, word)), 600)
    bits = [(word >> i) & 1 for i in range(w)]
    if not lsb:
        bits = bits[::-1]
    for i, b in enumerate(bits):
        for ph in range(Pd):
            assert level_at(tr, 400 + i * Pd + ph, 0) == b, (i, ph)
    assert level_at(tr, 400 + w * Pd, 0) == 0          # back to the idle level
    assert level_at(tr, 399, 0) == 0
    assert m.ports.ports[0].late == 0


def test_back_to_back_words_no_gap_and_idle_level():
    Pd = 4
    m, tr = run(prog(setreg(P.PERIOD, Pd), setreg(P.WIDTH, 4),
                     setreg(P.CFG, cfg(out=0, lsb=1, idle=1)),
                     setreg(P.START_AT, 300), setreg(P.TX, 0x0), setreg(P.TX, 0xF),
                     setreg(P.TX, 0x0)), 500)
    lv = [level_at(tr, 300 + c, 0) for c in range(3 * 4 * Pd)]
    assert lv == [0] * 16 + [1] * 16 + [0] * 16
    assert level_at(tr, 299, 0) == 1 and level_at(tr, 348, 0) == 1      # idle high


def test_start_at_late_when_word_comes_after_t():
    m, tr = run(prog(setreg(P.PERIOD, 4), setreg(P.WIDTH, 2), setreg(P.CFG, cfg(out=0, idle=1)),
                     setreg(P.START_AT, 20), setreg(P.TX, 0)), 300)
    first_low = next(e for e in edges(tr, 0) if e[1] == 0)    # (first edge is idle going high)
    assert first_low[0] > 20
    assert m.ports.ports[0].late == 1


@pytest.mark.parametrize("mode", [0, 1, 2, 3])
def test_spi_clock_modes(mode):
    cpol, cpha, Pd = mode >> 1, mode & 1, 8
    m, tr = run(prog(setreg(P.PERIOD, Pd), setreg(P.WIDTH, 2),
                     setreg(P.CFG, cfg(out=0, clk=1, clk_en=1, cpol=cpol, cpha=cpha)),
                     setreg(P.START_AT, 300), setreg(P.TX, 0b10)), 400)
    for i in range(2):
        for ph in range(Pd):
            active = ph >= Pd // 2 if cpha == 0 else ph < Pd // 2
            assert level_at(tr, 300 + i * Pd + ph, 1) == cpol ^ active, (i, ph)
    assert level_at(tr, 299, 1) == cpol and level_at(tr, 300 + 2 * Pd, 1) == cpol


def test_loopback_rx_word():
    # out pin 2 (uo_out[2]) looped back as in pin 2: RX gets the TX word, sampled mid-bit
    m, tr = run(prog(setreg(P.PERIOD, 6), setreg(P.WIDTH, 12), setreg(P.CFG, cfg(out=2, inp=2)),
                     setreg(P.TX, 0xABC), setreg(P.TX, 0x123),
                     lw(5, R_PORT, P.RX), lw(6, R_PORT, P.RX)), 800)
    assert m.status[0] == HALT_EBREAK
    assert (m.regs[0][5], m.regs[0][6]) == (0xABC, 0x123)


def test_tx_fifo_full_blocks():
    m, tr = run(prog(setreg(P.PERIOD, 50), setreg(P.WIDTH, 8), setreg(P.CFG, cfg(out=0)),
                     [x for _ in range(6) for x in setreg(P.TX, 0x55)], lw(5, R_PORT, P.STATUS)),
                1200)
    st = m.regs[0][5]
    # 6 pushes: the first starts at once, 4 more fill the FIFO, the 6th waited for space
    assert st & 7 == 4 and (st >> 6) & 1
    assert m.status[0] == HALT_EBREAK


# ------------------------------------------------------------------------- WAIT / EVENT_TIME
@pytest.mark.parametrize("cond,start,change,expect", [
    (P.WAIT_RISE, 0, 1 << 15, 1),
    (P.WAIT_FALL, 1 << 15, 0, 1),
    (P.WAIT_HIGH, 0, 1 << 15, 1),
])
def test_wait_event_time_is_exact(cond, start, change, expect):
    words = prog(setreg(P.CFG, cfg(inp=15)), setreg(P.WAIT, cond), lw(5, R_PORT, P.EVENT_TIME))
    m, tr = run(words, 400, inputs={0: start, 257: change})
    assert m.regs[0][5] == 257                # the first cycle the pin had changed
    assert m.status[0] == HALT_EBREAK


def test_wait_level_already_true_fires_next_cycle():
    m, tr = run(prog(setreg(P.CFG, cfg(inp=15)), setreg(P.WAIT, P.WAIT_LOW),
                     lw(5, R_PORT, P.EVENT_TIME), lw(6, R_PORT, P.STATUS)), 200)
    t = m.regs[0][5]
    assert t > 0 and (m.regs[0][6] >> 8) & 1 == 0


def test_wait_timeout():
    m, tr = run(prog(setreg(P.PERIOD, 10), setreg(P.CFG, cfg(inp=15)),
                     setreg(P.WAIT, P.WAIT_RISE | (5 << 16)), lw(5, R_PORT, P.EVENT_TIME),
                     lw(6, R_PORT, P.STATUS)), 400)
    assert (m.regs[0][6] >> 8) & 1 == 1       # timed out
    # fires exactly 5 periods (50 cycles) after the WAIT store committed
    wait_commit = next(r.cycle for r in RETIRES if r.mem_wmask and r.mem_addr == BASE + P.WAIT)
    assert m.regs[0][5] == wait_commit + 50


# ------------------------------------------------------------------------- pin mux
def test_open_drain_on_uio_pin():
    # uio[1] = GPIO pin 8, open-drain: drives 0 (oe=1) for a 0 bit, releases (oe=0) for a 1 bit
    m, tr = run(prog(setreg(P.PERIOD, 4), setreg(P.WIDTH, 2),
                     setreg(P.CFG, cfg(out=8, od=1, idle=1, lsb=1)),
                     setreg(P.START_AT, 300), setreg(P.TX, 0b10)), 400)
    oe = {n: (o >> 1) & 1 for n, _, o in tr}
    val = {n: (v >> 8) & 1 for n, v, _ in tr}
    assert [oe[300 + c] for c in range(8)] == [1] * 4 + [0] * 4
    assert all(val[n] == 0 for n in val)       # an open-drain pin never drives 1
    assert oe[299] == 0 and oe[308] == 0       # idle high = released


def test_lower_port_wins_shared_pin():
    m, tr = run(prog(setreg(P.CFG, cfg(out=3, idle=1), port=1), setreg(P.CFG, cfg(out=3, idle=0)),
                     addi(5, 0, 0)), 200)
    assert level_at(tr, 150, 3) == 0           # port 0 (idle 0) beats port 1 (idle 1)


def test_gpio_drives_pin_when_port_disabled():
    m, tr = run(prog(lui(11, 0x20000), addi(12, 0, 1 << 4), sw(12, 11, 0x100),
                     setreg(P.CFG, cfg(out=4, idle=0, en=0))), 200)
    assert level_at(tr, 150, 4) == 1


# ------------------------------------------------------------------------- CRC
def test_crc_fed_by_tx_bits_matches_reference():
    msg = [0x31, 0x32, 0x33]
    words = prog(setreg(P.PERIOD, 2), setreg(P.WIDTH, 8), setreg(P.CFG, cfg(out=0, lsb=1)),
                 setreg(P.CRC_CFG, 31 | (1 << 5) | (1 << 7)), setreg(P.CRC_POLY, 0xEDB88320),
                 setreg(P.CRC_VALUE, 0xFFFFFFFF),
                 [x for b in msg for x in setreg(P.TX, b)], setreg(P.TX, 0),
                 lw(5, R_PORT, P.STATUS))
    m, tr = run(words, 600)
    from metronome.crc import crc_bits, bytes_to_bits
    ref = crc_bits(bytes_to_bits(bytes(msg + [0]), lsb_first=True), 32, 0xEDB88320,
                   init=0xFFFFFFFF, reflected=True)
    assert m.ports.ports[0].crc.value == ref
    # and that is the standard CRC-32 (zlib) of the bytes sent
    import zlib
    assert ref ^ 0xFFFFFFFF == zlib.crc32(bytes(msg + [0]))
