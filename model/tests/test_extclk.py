"""External clock (Plan 3 Task 3) in the ISS: CFG[21] EXTCLK shifts on edges of the clock pin
(CFG[14:10]) instead of the PERIOD timer; CFG[22] FRAME turns in-pin changes while the clock
is high into START/STOP flags that abort the transfer; clock stretching holds an open-drain
clock pin low while the port has no word. Rules: model/metronome/ports.py docstring.

gpio_in here is the synchronized level (what the ports see). A controller at the pads sees
our out pin three cycles late in these terms: its edge is seen by the port 2 cycles after the
pad edge, and the pad shows the pin-mux output one cycle after the mux. So it reads, at the
pad time of its sample edge s (port view), the mux level of cycle s - 3."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from metronome.enc import li, lw, sw, addi, jal  # noqa: E402
from metronome.iss import DMEM_BASE  # noqa: E402
from metronome import ports as P  # noqa: E402
from metronome.crc import Crc  # noqa: E402
from test_ports import prog, cfg, setreg, run, edges, R_PORT  # noqa: E402

SCK, MOSI, CS = 15, 16, 17          # ui_in[3], ui_in[4], ui_in[5]
MISO = 0                            # uo_out[0]
EXT, FRAME = P.CFG_EXTCLK, P.CFG_FRAME
R_PTR = 11


def schedule(events, init=0):
    """events: list of (cycle, pin, level) -> {cycle: gpio_in} (full values)."""
    out, v = {0: init}, init
    for c, pin, lvl in sorted(events):
        v = (v & ~(1 << pin)) | (lvl << pin)
        out[c] = v
    return out


def spi_frames(mode, half, t0, data, sck=SCK, mosi=MOSI, gap=0):
    """An SPI controller (MSB first, 8-bit words): events for its SCK/MOSI and the cycles of
    its sample edges (port view). Words follow each other with `gap` extra cycles."""
    cpol, cpha = mode >> 1, mode & 1
    ev = [(0, sck, cpol)]
    samples, t = [], t0
    for byte in data:
        for i in range(8):
            b = (byte >> (7 - i)) & 1
            if cpha == 0:
                ev.append((t, mosi, b))                      # data before the leading edge
                ev.append((t + half, sck, 1 - cpol))         # leading = sample
                samples.append(t + half)
                ev.append((t + 2 * half, sck, cpol))         # trailing = drive
            else:
                ev.append((t, sck, 1 - cpol))                # leading = drive
                ev.append((t, mosi, b))
                ev.append((t + half, sck, cpol))             # trailing = sample
                samples.append(t + half)
            t += 2 * half
        t += gap
    return ev, samples


def drain_loop(port=0):
    return prog(li(R_PTR, DMEM_BASE), lw(5, R_PORT, P.RX + 0x100 * port), sw(5, R_PTR, 0),
                addi(R_PTR, R_PTR, 4), jal(0, -12))


def received(m, n):
    return m.dmem[:n]


def controller_reads(trace, samples):
    """MISO bits as a controller at the pads reads them (mux level of cycle s - 3)."""
    by = {n: v for n, v, _ in trace}
    return [(by[s - 3] >> MISO) & 1 for s in samples]


def bytes_of(bits):
    return [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]


def target(mode, words, period=8, extra=0):
    c = cfg(out=MISO, inp=MOSI, clk=SCK, cpol=mode >> 1, cpha=mode & 1) | EXT | extra
    return prog(setreg(P.PERIOD, period), setreg(P.WIDTH, 8), setreg(P.CFG, c),
                *[setreg(P.TX, w) for w in words])


# ------------------------------------------------------------------ SPI target
@pytest.mark.parametrize("mode", range(4))
@pytest.mark.parametrize("half", [4, 7])
def test_spi_target_all_modes(mode, half):
    sent = [0xA5, 0x3C, 0x81, 0x7E]
    got = [0x5A, 0xC3, 0x0F, 0xF0]
    ev, samples = spi_frames(mode, half, 400, got)
    m, tr = run(prog(target(mode, sent), drain_loop()), 400 + 80 * half,
                schedule(ev, (mode >> 1) << SCK))
    assert received(m, 4) == got
    assert bytes_of(controller_reads(tr, samples)) == sent
    assert m.ports.ports[0].rx_overflow == 0


def test_spi_target_half_period_3_is_too_fast():
    """The documented limit is exact: with 3 cycles from drive to sample edge, the controller
    still reads the previous bit (receiving still works: each level lasts >= 2 cycles)."""
    sent, got = [0xA5, 0x3C], [0x5A, 0xC3]
    ev, samples = spi_frames(0, 3, 400, got)
    m, tr = run(prog(target(0, sent), drain_loop()), 600, schedule(ev))
    assert received(m, 2) == got
    assert bytes_of(controller_reads(tr, samples)) != sent


def test_exact_cycles_of_sample_and_drive():
    """Bit i+1 shows on the mux in the cycle after the drive edge is seen; the sampled level is
    the in pin's level in the very cycle the sample edge is seen."""
    ev = [(0, SCK, 0)]
    # byte 0b10110010 in, with MOSI glitches around each sample edge (only cycle s counts)
    t, bits, samples, drives = 300, [1, 0, 1, 1, 0, 0, 1, 0], [], []
    for b in bits:
        ev += [(t, MOSI, 1 - b), (t + 5, MOSI, b), (t + 6, MOSI, 1 - b)]
        ev += [(t + 5, SCK, 1), (t + 10, SCK, 0)]
        samples.append(t + 5)
        drives.append(t + 10)
        t += 12
    m, tr = run(prog(target(0, [0x96]), drain_loop()), t + 50, schedule(ev))
    assert received(m, 1) == [0b10110010]
    e = [n for n, _ in edges(tr, MISO)]
    exp_bits = [(0x96 >> (7 - i)) & 1 for i in range(8)]
    # changes happen exactly one cycle after the drive edge that ends a bit whose next bit differs
    want = [drives[i] + 1 for i in range(7) if exp_bits[i] != exp_bits[i + 1]]
    assert [x for x in e if x > 300] == want + ([drives[7] + 1] if exp_bits[7] != 0 else [])


def test_cpha1_leading_edge_does_nothing_and_word_ends_at_next_leading_edge():
    ev, samples = spi_frames(1, 5, 300, [0xC3])
    m, tr = run(prog(target(1, [0x81, 0x55]), drain_loop()), 700, schedule(ev))
    p = m.ports.ports[0]
    assert received(m, 1) == [0xC3]
    assert bytes_of(controller_reads(tr, samples)) == [0x81]
    # after the frame the first word is still "running" (its end is the next drive edge)
    assert p.busy and p.word == 0x81 and p.txq == [0x55]


def test_word_missing_at_drive_edge_leaves_rest_level():
    """Only one word queued for two clocked bytes: the second byte is not received and the
    pin shows the CFG idle level (1)."""
    ev, samples = spi_frames(0, 5, 300, [0x12, 0x34])
    c = cfg(out=MISO, inp=MOSI, clk=SCK, idle=1) | EXT
    m, tr = run(prog(setreg(P.WIDTH, 8), setreg(P.CFG, c), setreg(P.TX, 0x00), drain_loop()),
                600, schedule(ev))
    assert m.dmem[:2] == [0x12, m.dmem[1]] and m.dmem[1] == 0
    assert controller_reads(tr, samples)[8:] == [1] * 8
    assert not m.ports.ports[0].busy


def test_lsb_first_width_12_and_crc_feed():
    """LSB-first 12-bit words; the CRC unit (RX feed) sees exactly the sampled bits."""
    word_in = 0xB4D
    bits = [(word_in >> i) & 1 for i in range(12)]
    ev, t = [(0, SCK, 0)], 300
    samples = []
    for b in bits:
        ev += [(t, MOSI, b), (t + 4, SCK, 1), (t + 8, SCK, 0)]
        samples.append(t + 4)
        t += 8
    c = cfg(out=MISO, inp=MOSI, clk=SCK, lsb=1) | EXT
    m, tr = run(prog(setreg(P.CRC_CFG, 7 | 2 << 7), setreg(P.CRC_POLY, 0x07),
                     setreg(P.CRC_VALUE, 0), setreg(P.WIDTH, 12), setreg(P.CFG, c),
                     setreg(P.TX, 0x5A3), drain_loop()), t + 40, schedule(ev))
    assert received(m, 1) == [word_in]
    assert controller_reads(tr, samples) == [(0x5A3 >> i) & 1 for i in range(12)]
    ref = Crc()
    ref.cycle(cfg=7 | 2 << 7, poly=0x07, value=0, bit=None)
    for b in bits:
        ref.cycle(bit=b)
    assert m.ports.ports[0].crc.value == ref.value


# ------------------------------------------------------------------ clock stretching
SCL, SDA = 8, 9                      # uio[1], uio[2] (open-drain capable)


def test_stretch_holds_clock_until_word_then_releases_after_half_period():
    """A drive edge (SCL falls) with no word: the port pulls its clock pin low from the next
    cycle; a word pushed later shows its first bit at t0 and the clock is released at
    t0 + PERIOD//2 + 1."""
    per = 10
    c = cfg(out=SDA, inp=SDA, clk=SCL, clk_en=1, od=1, idle=1) | EXT
    ev = [(0, SCL, 1), (0, SDA, 1), (300, SCL, 0)]
    push_at = 700
    m, tr = run(prog(setreg(P.PERIOD, per), setreg(P.WIDTH, 8), setreg(P.CFG, c),
                     li(6, 0x2000_0000), li(10, push_at), sw(10, 6, 0x204),
                     setreg(P.TX, 0x7F)), 900, schedule(ev))
    oe = {n: o for n, _, o in tr}
    held = [n for n in sorted(oe) if (oe[n] >> (SCL - 7)) & 1]
    assert held[0] == 301                                  # stretch from the next cycle
    p = m.ports.ports[0]
    t0 = next(n for n in sorted(oe) if n > 301 and (oe[n] >> (SDA - 7)) & 1)   # bit 0 = 0
    assert held[-1] == t0 + per // 2 and held == list(range(301, t0 + per // 2 + 1))
    assert p.busy and not p.stretch


def test_no_stretch_while_words_follow_back_to_back():
    c = cfg(out=SDA, inp=SDA, clk=SCL, clk_en=1, od=1, idle=1) | EXT
    ev = [(0, SCL, 0), (0, SDA, 1)]
    t = 400
    for _ in range(16):                     # two 8-bit words: sample on rise, drive on fall
        ev += [(t, SCL, 1), (t + 6, SCL, 0)]
        t += 12
    m, tr = run(prog(setreg(P.WIDTH, 8), setreg(P.CFG, c), setreg(P.TX, 0xFF),
                     setreg(P.TX, 0xFF)), t + 40, schedule(ev))
    held = [n for n, _, o in tr if (o >> (SCL - 7)) & 1]
    # the very last drive edge leaves the port without a word: held from there on only
    assert held and held[0] == t - 12 + 6 + 1


# ------------------------------------------------------------------ framing (I2C START/STOP)
def run_frame(ev, extra=FRAME, words=(0x1FF, 0x0AA), more=()):
    c = cfg(out=SDA, inp=SDA, clk=SCL, od=1, idle=1) | EXT | extra
    return run(prog(setreg(P.WIDTH, 9), setreg(P.CFG, c), *[setreg(P.TX, w) for w in words],
                    *more), 700, schedule(ev, (1 << SCL) | (1 << SDA)))


def test_start_and_stop_flags_and_abort():
    ev = [(400, SDA, 0),                       # START: SDA falls while SCL high
          (410, SCL, 0), (420, SCL, 1), (430, SCL, 0),   # one bit clocked (sampled 0)
          (440, SDA, 1), (450, SCL, 1),        # SDA rises while SCL low: nothing
          (460, SDA, 0), (470, SDA, 1)]        # START then STOP while SCL high
    m, tr = run_frame(ev)
    p = m.ports.ports[0]
    assert p.st_start == 1 and p.st_stop == 1
    assert m.ports.ports[0].status() & (P.ST_START | P.ST_STOP) == P.ST_START | P.ST_STOP
    # first word aborted at 400 (unsampled), second started 401, it got a bit, then was
    # aborted at 460; nothing left
    assert not p.busy and p.txq == [] and p.rxq == []


def test_framing_exact_rules():
    """Clock and data changing in the same cycle (SCL falls, SDA changes) is not a framing
    event; a data change in the cycle the clock rises is not one either."""
    ev = [(400, SCL, 0), (400, SDA, 0),        # same cycle: SCL falls with SDA
          (420, SCL, 1), (420, SDA, 1),        # same cycle: SCL rises with SDA
          (440, SDA, 0)]                       # SCL high in 439 and 440: START
    m, tr = run_frame(ev, words=())
    p = m.ports.ports[0]
    assert p.st_start == 1 and p.st_stop == 0


def test_flags_need_frame_and_clear_by_write_one():
    ev = [(400, SDA, 0), (410, SDA, 1)]
    m, _ = run_frame(ev, extra=0)
    assert m.ports.ports[0].st_start == 0 and m.ports.ports[0].st_stop == 0
    assert m.ports.ports[0].busy                       # nothing aborted without FRAME
    m, _ = run_frame(ev, more=[li(6, 0x2000_0000), li(10, 600), sw(10, 6, 0x204),
                               setreg(P.STATUS, P.ST_START)])
    assert m.ports.ports[0].st_start == 0 and m.ports.ports[0].st_stop == 1


def test_in_pin_change_follows_cfg_one_cycle_later():
    """A CFG write in cycle n selects the new in pin from n+1 (as the RTL's registered select).
    Found by random programs 15, 19, 24, 31, 34, 40 of rgen_ports: the ISS switched in n."""
    high = {0: 1 << SCL | 1 << SDA}                    # clock and SDA high, MOSI low, no edges
    on = cfg(out=31, inp=SDA, clk=SCL) | EXT | FRAME
    for new, start in ((cfg(out=31, inp=MOSI, clk=SCL), 0),              # leaves FRAME: no event
                       (cfg(out=31, inp=MOSI, clk=SCL) | EXT | FRAME, 1)):   # stays: START
        m, _ = run(prog(setreg(P.CFG, on), setreg(P.STATUS, P.ST_START | P.ST_STOP),
                        setreg(P.CFG, new)), 400, high)
        p = m.ports.ports[0]
        assert (p.st_start, p.st_stop) == (start, 0)


def test_extclk_off_ignores_clock_pin():
    """Without EXTCLK the clock pin is not an input: a timed transfer is unchanged."""
    c = cfg(out=MISO, inp=MOSI, clk=SCK)
    ev = [(t, SCK, (t // 3) & 1) for t in range(1, 500, 3)]
    m, tr = run(prog(setreg(P.PERIOD, 4), setreg(P.WIDTH, 8), setreg(P.CFG, c),
                     setreg(P.START_AT, 300), setreg(P.TX, 0xA5)), 400, schedule(ev))
    e = edges(tr, MISO)
    assert e[0] == (300, 1) and (308, 1) in e and (304, 0) in e


# ------------------------------------------------------------------ programs for the GPU
# cross-check (tests/test_gpu_iss.py runs each on both models and compares every cycle's pads)
def _ext_programs():
    out = {}
    for mode in range(4):
        ev, _ = spi_frames(mode, 4, 300, [0x5A, 0xC3, 0x0F])
        out[f"spi_mode{mode}"] = (prog(target(mode, [0xA5, 0x3C, 0x81, 0x7E]), drain_loop()),
                                  schedule(ev, (mode >> 1) << SCK))
    ev, _ = spi_frames(0, 5, 300, [0x12, 0x34, 0x56, 0x78, 0x9A, 0xBC])   # RX overflow
    out["spi_overflow_lsb"] = (prog(target(0, [1, 2, 3, 4], extra=1 << 15), setreg(P.TX, 5),
                                    setreg(P.TX, 6)), schedule(ev))
    ev = [(0, SCL, 1), (0, SDA, 1), (300, SDA, 0), (310, SDA, 1)]
    out["flags_w1c"] = (prog(setreg(P.CFG, cfg(out=SDA, inp=SDA, clk=SCL, od=1, idle=1) |
                                    EXT | FRAME),
                             li(6, 0x2000_0000), li(10, 400), sw(10, 6, 0x204),
                             setreg(P.STATUS, P.ST_STOP)), schedule(ev, (1 << SCL) | (1 << SDA)))
    ev, _ = spi_frames(0, 4, 300, [0xB4])
    out["spi_crc_tx"] = (prog(setreg(P.CRC_CFG, 7 | 1 << 7), setreg(P.CRC_POLY, 0x07),
                              target(0, [0x96]), drain_loop()), schedule(ev))
    c = cfg(out=SDA, inp=SDA, clk=SCL, clk_en=1, od=1, idle=1) | EXT | FRAME
    ev = [(0, SCL, 1), (0, SDA, 1), (300, SDA, 0), (310, SCL, 0)]
    t = 330
    for b in [1, 0, 1, 0, 0, 0, 0, 1, 1]:
        ev += [(t, SDA, b), (t + 5, SCL, 1), (t + 15, SCL, 0)]
        t += 20
    ev += [(t + 200, SDA, 0), (t + 210, SCL, 1), (t + 220, SDA, 1)]   # STOP after a stretch
    out["i2c_like"] = (prog(setreg(P.PERIOD, 6), setreg(P.WIDTH, 8), setreg(P.CFG, c),
                            li(6, 0x2000_0000), li(10, 320), sw(10, 6, 0x204),
                            setreg(P.TX, 0xFF), lw(5, R_PORT, P.RX), setreg(P.WIDTH, 1),
                            setreg(P.TX, 0), li(10, 900), sw(10, 6, 0x204),
                            setreg(P.TX, 0x1), setreg(P.STATUS, P.ST_START)),
                       schedule(ev, (1 << SCL) | (1 << SDA)))
    # loopback: port 1 is a timed SPI controller on uo_out[1] (SCK) and uo_out[2] (MOSI), port 0
    # the external-clock target reading them back; MISO = uo_out[0] back to port 1
    ctl = cfg(out=2, inp=MISO, clk=1, clk_en=1)
    tgt = cfg(out=MISO, inp=2, clk=1) | EXT
    out["loopback"] = (prog(setreg(P.WIDTH, 8), setreg(P.CFG, tgt), setreg(P.TX, 0xC6),
                            setreg(P.PERIOD, 12, port=1), setreg(P.WIDTH, 8, port=1),
                            setreg(P.CFG, ctl, port=1), setreg(P.TX, 0x3B, port=1),
                            lw(5, R_PORT, P.RX), lw(6, R_PORT, P.RX + 0x100)), None)
    return out


EXT_PROGRAMS = _ext_programs()


def test_loopback_controller_and_target_on_one_chip():
    """Port 1 (timed SPI controller, mode 0, P = 12) clocks port 0 (external-clock target)
    through the uo_out read-back pins: both words cross."""
    w, inp = EXT_PROGRAMS["loopback"]
    m, _ = run(w, 800, inp)
    assert m.regs[0][5] == 0x3B and m.regs[0][6] == 0xC6


def test_i2c_like_sequence():
    """START, address byte with stretch, ACK bit by software, STOP: flags and data."""
    w, inp = EXT_PROGRAMS["i2c_like"]
    m, tr = run(w, 1400, inp)
    p = m.ports.ports[0]
    assert m.regs[0][5] == 0b10100001                # address byte as sampled
    assert p.st_start == 0 and p.st_stop == 1        # START cleared by software, STOP seen
    held = [n for n, _, o in tr if (o >> (SCL - 7)) & 1]
    assert held                                      # stretched after the address byte
