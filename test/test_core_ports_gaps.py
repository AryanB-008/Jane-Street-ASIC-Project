"""Timed-port corners mutation testing found untested (mutation/RESULTS.txt, mt_port survivors),
RTL in lockstep with the ISS on every instruction and every pad, every cycle (tb_core):

- big_times: the NOW counter starts near large values (bench `now0`) so START_AT / OUT_AT /
  EVENT_TIME times use every bit 0..31 with both values, cross 2^31 (the "reached" sign
  compare) and the 32-bit wrap; late START_AT / OUT_AT, a START_AT 2^31 + 64 "ahead" (= late),
  one 2^31 - 16 ahead (held), WAIT hits and timeouts, registers read back;
- long_counts: PERIOD 0xFFFF / 0x3A87 / 0x0A85 transfers (SPI clock both phases) and WAIT
  timeouts counting long periods and long period counts (> 2^16 cycles), all four ports at once;
- wait_count_ffff: WAIT timeout of 65535 periods (PERIOD 2: 131070 cycles);
- clamps: PERIOD / WIDTH write clamps and readback of every register after other writes;
- widths_{msb,lsb}: every WIDTH 1..32, MSB and LSB first, a word and its complement through a
  loopback pin (TX bits and RX bits both checked);
- cfg_start_k: a CFG write (enable, bit order, clock polarity, idle) in the same cycle as a
  transfer start (START_AT reached), swept over the cycle relation k;
- sniff_cfg_edge: SNIFF set by a CFG write in a cycle where the pin changes;
- late_sweep: a transfer started exactly d cycles after its START_AT for d = 0..~80 (LATE set
  for every d != 0), STATUS saved each time.
Programs are lists of instruction words built with model/metronome/enc.py, like
test_core_ports.py (no C needed: each is a few register writes).
"""
import os
import sys

import cocotb

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "model"))
sys.path.insert(0, os.path.join(HERE, "..", "model", "tests"))
sys.path.insert(0, HERE)

from lockstep import run_lockstep  # noqa: E402
from metronome.enc import EBREAK, li, lw, sw, addi, add, lui  # noqa: E402
from metronome import ports as P  # noqa: E402
from test_ports import prog, cfg, setreg, BASE, R_PORT  # noqa: E402

M32 = 0xFFFF_FFFF
R_MMIO, R_DMEM = 11, 8          # x11 = MMIO base (NOW at +0x200), x8 = DMEM base
NOW_OFF = 0x200
IN_PIN = 15                     # synchronized input pad driven by the bench


def wrap(*items):
    return prog(li(R_PORT, BASE), lui(R_MMIO, 0x20000), lui(R_DMEM, 0x10000), *items, EBREAK)


class Store:
    """Saves loaded values to consecutive DMEM words (compared RTL vs ISS at the end)."""
    def __init__(self):
        self.n = 0

    def __call__(self, reg):
        self.n += 1
        return [sw(reg, R_DMEM, 4 * (self.n - 1))]

    def load(self, off, port=0, reg=5):
        return [lw(reg, R_PORT, off + 0x100 * port)] + self(reg)


def at_now(off, value_from_now, port=0):
    """Write port register `off` with NOW (read now) + value_from_now."""
    return [lw(13, R_MMIO, NOW_OFF)] + li(12, value_from_now) + \
        [add(13, 13, 12), sw(13, R_PORT, off + 0x100 * port)]


# ------------------------------------------------------------------------- big times
BIG_NOW0 = {
    "7fff": 0x7FFF_FE80,     # crosses 2^31 during the run
    "ffff": 0xFFFF_FE80,     # crosses the 32-bit wrap
    "5555": 0x5555_5400,     # alternating bits ...
    "aaaa": 0xAAAA_AA00,     # ... and their complement
    "0fff": 0x0FFF_FF00,     # carries into bit 28 during the run
    "c00f": 0xC00F_FF40,     # bit 20 set while bit 31 set, carries into bit 20
}


def big_times(n0):
    s = Store()
    t = lambda d: (n0 + d) & M32   # noqa: E731  absolute time
    return wrap(
        # port 0: transfer at an absolute START_AT, two OUT_ATs at absolute times
        setreg(P.PERIOD, 3), setreg(P.WIDTH, 6), setreg(P.CFG, cfg(out=0, idle=1)),
        setreg(P.START_AT, t(260)), setreg(P.TX, 0x2D),
        setreg(P.OUT_VAL, 0), setreg(P.OUT_AT, t(420)), setreg(P.OUT_VAL, 1),
        setreg(P.OUT_AT, t(440)), s.load(P.STATUS),
        # port 1: a WAIT hit (input rises at cycle 520) and a WAIT timeout
        setreg(P.PERIOD, 3, port=1), setreg(P.CFG, cfg(inp=IN_PIN), port=1),
        setreg(P.WAIT, P.WAIT_RISE, port=1), s.load(P.EVENT_TIME, port=1),
        setreg(P.WAIT, P.WAIT_FALL | 9 << 16, port=1), s.load(P.EVENT_TIME, port=1),
        s.load(P.STATUS, port=1),
        # late OUT_AT and late START_AT (absolute times already past)
        setreg(P.OUT_VAL, 0), setreg(P.OUT_AT, t(8)), s.load(P.STATUS),
        setreg(P.STATUS, 0x80), setreg(P.START_AT, t(16)), setreg(P.TX, 0x15),
        s.load(P.STATUS), setreg(P.STATUS, 0x80),
        # START_AT 2^31 + 64 "ahead" reads as past: starts at once, LATE
        at_now(P.START_AT, 0x8000_0040), setreg(P.TX, 0x33), s.load(P.STATUS),
        setreg(P.STATUS, 0x80),
        # START_AT 2^31 - 16 ahead: held (word stays queued), then the port is disabled
        at_now(P.START_AT, 0x7FFF_FFF0), setreg(P.TX, 0x0F), s.load(P.STATUS),
        setreg(P.CFG, cfg(out=0, idle=1, en=0)), s.load(P.STATUS),
        # OUT_AT relative to NOW on port 2
        setreg(P.CFG, cfg(out=5), port=2), setreg(P.OUT_VAL, 1, port=2),
        at_now(P.OUT_AT, 40, port=2), s.load(P.STATUS, port=2),
        s.load(P.STATUS), s.load(P.EVENT_TIME, port=1), s.load(P.CFG), s.load(P.PERIOD),
        s.load(P.WIDTH), s.load(P.OUT_VAL),
        [lw(5, R_MMIO, NOW_OFF)], s(5))


# ------------------------------------------------------------------------- long counts
def long_counts():
    s = Store()
    return wrap(
        # port 0: PERIOD 0xFFFF, one bit + SPI clock (CPHA 0); WAIT timeout 1 period
        setreg(P.PERIOD, 0xFFFF), setreg(P.WIDTH, 1),
        setreg(P.CFG, cfg(out=0, clk=1, clk_en=1, inp=IN_PIN)), setreg(P.TX, 1),
        setreg(P.WAIT, P.WAIT_FALL | 1 << 16),
        # port 1: PERIOD 0x3A87 (P/2 has bit 12 set), 3 bits, CPHA 1 CPOL 1; timeout 4 periods
        setreg(P.PERIOD, 0x3A87, port=1), setreg(P.WIDTH, 3, port=1),
        setreg(P.CFG, cfg(out=2, clk=3, clk_en=1, cpol=1, cpha=1, inp=IN_PIN), port=1),
        setreg(P.TX, 0b101, port=1), setreg(P.WAIT, P.WAIT_FALL | 4 << 16, port=1),
        # port 2: PERIOD 2, a timeout of 0x7C1F periods (bits 0-4, 10-14)
        setreg(P.CFG, cfg(inp=IN_PIN), port=2), setreg(P.WAIT, P.WAIT_FALL | 0x7C1F << 16, port=2),
        # port 3: PERIOD 0x0A85 loopback, 4 bits LSB first; WAIT hit by the input rising at
        # cycle 40000 (after 14 periods of its timeout count, mid-period), then a timeout of
        # 0x0401 periods of 41 cycles
        setreg(P.PERIOD, 0x0A85, port=3), setreg(P.WIDTH, 4, port=3),
        setreg(P.CFG, cfg(out=4, inp=4, lsb=1), port=3), setreg(P.TX, 0b1011, port=3),
        s.load(P.RX, port=3), s.load(P.STATUS, port=3),
        setreg(P.CFG, cfg(inp=IN_PIN), port=3),
        setreg(P.WAIT, P.WAIT_RISE | 0x40 << 16, port=3),
        s.load(P.EVENT_TIME, port=0), s.load(P.STATUS, port=0),
        s.load(P.EVENT_TIME, port=1), s.load(P.STATUS, port=1),
        s.load(P.EVENT_TIME, port=3), s.load(P.STATUS, port=3),
        setreg(P.PERIOD, 41, port=3), setreg(P.WAIT, P.WAIT_FALL | 0x0401 << 16, port=3),
        s.load(P.EVENT_TIME, port=2), s.load(P.STATUS, port=2),
        s.load(P.EVENT_TIME, port=3), s.load(P.STATUS, port=3),
        s.load(P.PERIOD, port=0), s.load(P.PERIOD, port=1), s.load(P.PERIOD, port=3))


def wait_count_ffff():
    s = Store()
    return wrap(setreg(P.CFG, cfg(inp=IN_PIN)), setreg(P.WAIT, P.WAIT_RISE | 0xFFFF << 16),
                s.load(P.EVENT_TIME), s.load(P.STATUS),
                # a second one at PERIOD 0x8001 with 2 periods: counter bit 15
                setreg(P.PERIOD, 0x8001), setreg(P.WAIT, P.WAIT_RISE | 2 << 16),
                s.load(P.EVENT_TIME), s.load(P.STATUS))


# ------------------------------------------------------------------------- clamps, readback
def clamps():
    s = Store()
    items = []
    for v in (0, 1, 2, 3, 0x80, 0xC5, 0x0A85, 0x7FFF, 0x8000, 0xFFFF, 0x1_0000, 0x1_0005,
              0xFFFF_0001, 0xFFFF_FFFF):
        items += [setreg(P.PERIOD, v), s.load(P.PERIOD)]
    for v in (0, 1, 7, 24, 31, 32, 33, 40, 63, 64, 0x41, 0x60, 0xFFFF_FFE0, 0xFFFF_FFFF):
        items += [setreg(P.WIDTH, v), s.load(P.WIDTH)]
    for v in (M32, 0x5555_5555, 0xAAAA_AAAA, 0x3FE0_0000, cfg(out=1, idle=1, cpol=1)):
        # CFG, then writes to every other writable register, then CFG and STATUS read back
        items += [setreg(P.CFG, v, port=2), setreg(P.PERIOD, 0x1234, port=2),
                  setreg(P.WIDTH, 5, port=2), setreg(P.OUT_VAL, 1, port=2),
                  setreg(P.START_AT, 0x7FFF_FFFF, port=2), setreg(P.STATUS, 0x780, port=2),
                  setreg(P.CRC_CFG, 0x1FF, port=2),
                  s.load(P.CFG, port=2), s.load(P.STATUS, port=2), s.load(P.OUT_VAL, port=2),
                  s.load(P.CRC_CFG, port=2)]
    items += [setreg(P.CFG, 0, port=2)]
    return wrap(*items)


# ------------------------------------------------------------------------- every width
WORDS = [0x9E37_79B9, 0x6A09_E667, 0xBB67_AE85, 0x3C6E_F372]


def widths(lsb):
    s = Store()
    items = [setreg(P.PERIOD, 2), setreg(P.CFG, cfg(out=2, inp=2, lsb=lsb, idle=lsb))]
    for w in range(1, 33):
        word = WORDS[w % 4] ^ (w * 0x0101_0101)
        items += [setreg(P.WIDTH, w)]
        for x in (word, ~word & M32):
            items += [setreg(P.TX, x), s.load(P.RX)]
    return wrap(*items)


# ------------------------------------------------------------------------- CFG write at start
def cfg_start(k):
    """START_AT = NOW + k with a word queued, then a CFG write (clock polarity/phase, idle level,
    bit order). With PERIOD 2 / WIDTH 6 the three parts give, over k = 24..40 (cycle numbers
    from the ISS, NOW = cycle):
      1. the CFG write commits in cycle 79; the transfer's start cycle (t0 - 1) moves from 70
         (k = 24) to 86 (k = 40): k = 33 starts it in the write's own cycle, k < 33 rewrites CFG
         during the transfer, k > 33 before it;
      2. port disabled with a word queued and START_AT reached: the enabling CFG write (cycle 131)
         starts the transfer in its own cycle (k <= 33), or START_AT does a little later;
      3. port enabled, word queued for START_AT = NOW + k + 4: the disabling CFG write (cycle
         167) lands in the start cycle at k = 29, after the start for k < 29.
    The bit order (LSB_FIRST) is only changed when the write is not in the middle of a transfer
    (k >= 33): changing it mid-transfer is a case where RTL and ISS differ (RTL shifts the word,
    the ISS indexes it with the current order), reported to the owner, not tested here."""
    base = cfg(out=0, clk=1, clk_en=1)
    other = cfg(out=0, clk=1, clk_en=1, lsb=int(k >= 33), cpol=1, cpha=1, idle=1)
    return wrap(
        setreg(P.PERIOD, 2), setreg(P.WIDTH, 6), setreg(P.CFG, base),
        at_now(P.START_AT, k), setreg(P.TX, 0b100110), setreg(P.CFG, other),
        [lw(5, R_PORT, P.STATUS)],
        # disabled port with a queued word and a reached START_AT: the enabling write starts it
        setreg(P.CFG, cfg(out=0, en=0)), at_now(P.START_AT, k), setreg(P.TX, 0b011001),
        setreg(P.CFG, cfg(out=0, lsb=1)),
        # enabled port, word queued for START_AT: a disabling write in the start cycle
        at_now(P.START_AT, k + 4), setreg(P.TX, 0b110101), setreg(P.CFG, cfg(out=0, en=0)),
        [lw(6, R_PORT, P.STATUS)], setreg(P.CFG, cfg(out=0)), [lw(7, R_PORT, P.STATUS)])


CFG_KS = list(range(24, 41))


def lsb_change_mid_transfer():
    """Reproducer of the RTL/ISS difference (not run by default: PORT_GAPS_KNOWN_DIFF=1):
    MSB-first 6-bit word 0b100110 at PERIOD 2, LSB_FIRST set by a CFG write during bit 5
    (cycle 79). ISS: bit 5 = word bit 5 (= 1); RTL: sh_tx[0] of the already shifted word (= 0).
    Pads differ at cycle 81 (the pad shows the port output one cycle later)."""
    return wrap(setreg(P.PERIOD, 2), setreg(P.WIDTH, 6), setreg(P.CFG, cfg(out=0)),
                at_now(P.START_AT, 22), setreg(P.TX, 0b100110),
                setreg(P.CFG, cfg(out=0, lsb=1)))


def sniff_cfg_edge():
    s = Store()
    return wrap(setreg(P.CFG, cfg(inp=9, en=0)), setreg(P.CFG, cfg(inp=9, en=0) | 1 << 30),
                s.load(P.RX), s.load(P.RX), s.load(P.RX), s.load(P.RX), s.load(P.STATUS),
                setreg(P.CFG, cfg(inp=9, en=0)), s.load(P.STATUS))


SNIFF_INPUTS = {c: (c & 1) << 9 for c in range(0, 400)}   # pin 9 changes every cycle


# ------------------------------------------------------------------------- LATE by d cycles
def late_sweep():
    s = Store()
    items = [setreg(P.PERIOD, 2), setreg(P.WIDTH, 1), setreg(P.CFG, cfg(out=0)),
             li(14, 0x55)]
    for d in range(0, 84, 3):
        # START_AT (NOW - d), then the word: the start (and the LATE check) is in the TX
        # commit cycle, a fixed number of cycles after the NOW read
        items += [[lw(13, R_MMIO, NOW_OFF), addi(13, 13, -d), sw(13, R_PORT, P.START_AT),
                   sw(14, R_PORT, P.TX), lw(5, R_PORT, P.STATUS)], s(5),
                  setreg(P.STATUS, 0x80)]
    # same with the word first is impossible (it would start at once); sweep the fine offsets
    for d in range(1, 84, 3):
        items += [[lw(13, R_MMIO, NOW_OFF), addi(13, 13, -d), addi(0, 0, 0),
                   sw(13, R_PORT, P.START_AT), sw(14, R_PORT, P.TX), lw(5, R_PORT, P.STATUS)],
                  s(5), setreg(P.STATUS, 0x80)]
    for d in range(2, 84, 3):
        items += [[lw(13, R_MMIO, NOW_OFF), addi(13, 13, -d), addi(0, 0, 0), addi(0, 0, 0),
                   sw(13, R_PORT, P.START_AT), sw(14, R_PORT, P.TX), lw(5, R_PORT, P.STATUS)],
                  s(5), setreg(P.STATUS, 0x80)]
    return wrap(*items)


# ------------------------------------------------------------------------- the tests
PROGRAMS = {f"big_times_{k}": (big_times(n0), n0, {0: 0, 520: 1 << IN_PIN}, 3000)
            for k, n0 in BIG_NOW0.items()}
PROGRAMS["long_counts"] = (long_counts(), None, {0: 0, 40000: 1 << IN_PIN}, 400_000)
PROGRAMS["clamps"] = (clamps(), None, None, 6000)
PROGRAMS["widths_msb"] = (widths(0), None, None, 20000)
PROGRAMS["widths_lsb"] = (widths(1), None, None, 20000)
PROGRAMS["sniff_cfg_edge"] = (sniff_cfg_edge(), None, SNIFF_INPUTS, 3000)
PROGRAMS["late_sweep"] = (late_sweep(), None, None, 20000)
for _k in CFG_KS:
    PROGRAMS[f"cfg_start_{_k:02d}"] = (cfg_start(_k), None, None, 3000)
# 131k cycles: run only when PORT_GAPS_LONG=1 (scripts/run-tests.sh sets it)
LONG = {"wait_count_ffff": (wait_count_ffff(), 0xFFFF_0000, None, 400_000)}
if os.environ.get("PORT_GAPS_LONG", "0") == "1":
    PROGRAMS.update(LONG)
if os.environ.get("PORT_GAPS_KNOWN_DIFF", "0") == "1":
    PROGRAMS["lsb_change_mid_transfer"] = (lsb_change_mid_transfer(), None, None, 3000)


@cocotb.test()
@cocotb.parametrize(name=sorted(PROGRAMS))
async def test_port_gap(dut, name):
    words, now0, inputs, max_cycles = PROGRAMS[name]
    await run_lockstep(dut, words, now0=now0, inputs=inputs, max_cycles=max_cycles)
