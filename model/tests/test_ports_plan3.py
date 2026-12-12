"""Plan 3, Task 1 port upgrades in the ISS: start on event (WAIT[2]), STATUS[10] (WAIT armed),
GPIO set/clear aliases, OUT_AT at the counter-wrap edge. Exact cycles, as in test_ports.py."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from metronome.enc import li, lw, sw, sb, sh, add, addi, lui, EBREAK  # noqa: E402
from metronome.iss import (Machine, HALT_EBREAK, GPIO_OUT_SET, GPIO_OUT_CLR,  # noqa: E402
                           GPIO_OE_SET, GPIO_OE_CLR)
from metronome import ports as P  # noqa: E402
from test_ports import prog, cfg, setreg, run, edges, level_at, RETIRES, BASE, R_PORT  # noqa: E402

M32 = 0xFFFF_FFFF


def commit_cycle(off):
    """NOW (= cycle here) at which the first store to port-0 register `off` committed."""
    return next(r.cycle for r in RETIRES if r.mem_wmask and r.mem_addr == BASE + off)


# ------------------------------------------------------------------------- start on event
@pytest.mark.parametrize("cond,start,change", [
    (P.WAIT_FALL, 1 << 15, 0),
    (P.WAIT_RISE, 0, 1 << 15),
    (P.WAIT_LOW, 1 << 15, 0),
    (P.WAIT_HIGH, 0, 1 << 15),
])
def test_start_on_event_starts_at_event_plus_period(cond, start, change):
    Pd = 10
    words = prog(setreg(P.PERIOD, Pd), setreg(P.WIDTH, 4), setreg(P.CFG, cfg(out=0, inp=15, lsb=1)),
                 setreg(P.WAIT, cond | P.WAIT_START), setreg(P.TX, 0b0110),
                 lw(5, R_PORT, P.EVENT_TIME), lw(6, R_PORT, P.STATUS))
    m, tr = run(words, 500, inputs={0: start, 301: change})
    assert m.regs[0][5] == 301                           # the event
    # the queued word was held until then; its first bit shows exactly at E + P
    assert edges(tr, 0) == [(321, 1), (341, 0)]
    for c in range(4 * Pd):
        assert level_at(tr, 311 + c, 0) == (0b0110 >> (c // Pd)) & 1
    assert m.ports.ports[0].late == 0 and m.status[0] == HALT_EBREAK


def test_start_on_event_samples_a_uart_frame():
    # a UART receiver with no software timing: falling start edge at 400, P = 8, 8N1; the
    # port samples data bits and the stop bit at E + (i+1)P + P/2
    Pd, byte = 8, 0xA6
    frame = [0] + [(byte >> i) & 1 for i in range(8)] + [1]
    inputs = {0: 1 << 16}
    for i, b in enumerate(frame):
        inputs[400 + i * Pd] = b << 16
    words = prog(setreg(P.PERIOD, Pd), setreg(P.WIDTH, 9), setreg(P.CFG, cfg(inp=16, lsb=1, idle=1)),
                 setreg(P.WAIT, P.WAIT_FALL | P.WAIT_START), setreg(P.TX, 0),
                 lw(5, R_PORT, P.RX), lw(6, R_PORT, P.EVENT_TIME), lw(7, R_PORT, P.STATUS))
    m, _ = run(words, 600, inputs=inputs)
    assert m.regs[0][6] == 400
    assert m.regs[0][5] == byte | 1 << 8
    assert m.regs[0][7] & (1 << 7) == 0                  # not late


def test_start_on_event_fires_in_commit_cycle():
    # WAIT_LOW on a low pin fires in the WAIT's own commit cycle E: start at E + P
    words = prog(setreg(P.PERIOD, 20), setreg(P.WIDTH, 2),
                 setreg(P.CFG, cfg(out=0, inp=15, idle=1)),
                 setreg(P.WAIT, P.WAIT_LOW | P.WAIT_START), setreg(P.TX, 0),
                 lw(5, R_PORT, P.EVENT_TIME))
    m, tr = run(words, 300)
    e = m.regs[0][5]
    assert e == commit_cycle(P.WAIT)
    assert [x for x in edges(tr, 0) if x[0] > e] == [(e + 20, 0), (e + 60, 1)]


def test_start_on_event_timeout_keeps_hold_until_start_at():
    words = prog(setreg(P.PERIOD, 5), setreg(P.WIDTH, 3), setreg(P.CFG, cfg(out=0, inp=15)),
                 setreg(P.WAIT, P.WAIT_RISE | P.WAIT_START | 4 << 16), setreg(P.TX, 0b111),
                 lw(5, R_PORT, P.EVENT_TIME), lw(6, R_PORT, P.STATUS),
                 setreg(P.START_AT, 400), lw(7, R_PORT, P.STATUS))
    m, tr = run(words, 500)
    assert m.regs[0][6] & 0x147 == 0x101                 # timed out, word still queued, idle
    assert edges(tr, 0) == [(400, 1), (415, 0)]          # released by START_AT, on time
    assert m.ports.ports[0].late == 0


def test_wait_without_start_bit_ends_hold():
    words = prog(setreg(P.PERIOD, 5), setreg(P.WIDTH, 2), setreg(P.CFG, cfg(out=0, inp=15)),
                 setreg(P.WAIT, P.WAIT_RISE | P.WAIT_START), setreg(P.TX, 0b11),
                 lw(6, R_PORT, P.STATUS), setreg(P.WAIT, P.WAIT_RISE | 2 << 16))
    m, tr = run(words, 300)
    assert m.regs[0][6] & 0x47 == 1                      # held: queued, not shifting
    second = [r.cycle for r in RETIRES if r.mem_wmask and r.mem_addr == BASE + P.WAIT][1]
    assert edges(tr, 0)[0] == (second + 1, 1)            # starts right after the hold ends


def test_start_on_event_late_word_sets_late():
    # the event arms START_AT(E + P); a word that comes after E + P starts late (LATE), like a
    # START_AT whose word came late
    words = prog(setreg(P.PERIOD, 2), setreg(P.WIDTH, 2), setreg(P.CFG, cfg(out=0, inp=15)),
                 setreg(P.WAIT, P.WAIT_LOW | P.WAIT_START), lw(5, R_PORT, P.EVENT_TIME),
                 addi(6, 0, 0), addi(6, 0, 0), setreg(P.TX, 0b11))
    m, tr = run(words, 300)
    assert m.ports.ports[0].late == 1
    assert edges(tr, 0)[0][0] == commit_cycle(P.TX) + 1


def test_start_at_write_cancels_start_on_event():
    words = prog(setreg(P.PERIOD, 4), setreg(P.WIDTH, 2), setreg(P.CFG, cfg(out=0, inp=15)),
                 setreg(P.WAIT, P.WAIT_RISE | P.WAIT_START), setreg(P.START_AT, 300),
                 setreg(P.TX, 0b11), lw(5, R_PORT, P.EVENT_TIME))
    m, tr = run(words, 400, inputs={0: 0, 200: 1 << 15})
    assert m.regs[0][5] == 200
    assert edges(tr, 0) == [(300, 1), (308, 0)]          # START_AT's time, not 200 + P


# ------------------------------------------------------------------------- STATUS[10]
def test_status_wait_armed_bit():
    words = prog(setreg(P.CFG, cfg(inp=15)), lw(4, R_PORT, P.STATUS),
                 setreg(P.WAIT, P.WAIT_RISE), lw(5, R_PORT, P.STATUS),
                 lw(6, R_PORT, P.EVENT_TIME), lw(7, R_PORT, P.STATUS),
                 setreg(P.WAIT, P.WAIT_RISE | 1 << 16), lw(8, R_PORT, P.EVENT_TIME),
                 lw(1, R_PORT, P.STATUS))
    m, _ = run(words, 600, inputs={0: 0, 300: 1 << 15})
    r = m.regs[0]
    assert (r[4] >> 10) & 1 == 0 and (r[5] >> 10) & 1 == 1 and (r[7] >> 10) & 1 == 0
    assert r[6] == 300
    assert (r[1] >> 10) & 1 == 0 and (r[1] >> 8) & 1 == 1      # timed out: fired too


def test_status_wait_armed_bit_is_exact():
    # read STATUS in the cycle the watcher fires: still armed (state at the start of the cycle)
    p = P.Port(0)
    p.cfg = cfg(inp=15)
    p.write(P.WAIT, P.WAIT_HIGH, 10)()
    p.tick(10, 0)
    assert p.status() >> 10 & 1 == 1
    p.tick(11, 1)                                         # fires in cycle 11
    assert p.status() >> 10 & 1 == 0 and p.event_time == 11


# ------------------------------------------------------------------------- OUT_AT at the wrap edge
@pytest.mark.parametrize("n", [100, 0x7FFF_FFF0, 0xFFFF_FFFF, 0])
def test_out_at_wrap_edge_acts_next_cycle(n):
    p = P.Port(0)
    p.cfg = cfg(out=0)
    p.out_val = 1
    t = (n - 0x7FFF_FFFF) & M32                         # reached at n, "2^31 ahead" at n+1
    act = p.write(P.OUT_AT, t, n)
    act()
    p.tick(n, 0)
    assert p.out_level == 1 and not p.oat_pending and p.late == 1
    # one earlier is not reached (2^31 ahead): pending, not late
    p2 = P.Port(0)
    p2.out_val = 1
    p2.write(P.OUT_AT, (t - 1) & M32, n)()
    p2.tick(n, 0)
    assert p2.oat_pending and p2.late == 0 and p2.out_level == 0


def test_out_at_wrap_edge_program():
    # T = (commit cycle) - (2^31 - 1), computed by the program from NOW
    words = prog(setreg(P.CFG, cfg(out=0)), setreg(P.OUT_VAL, 1),
                 lui(12, 0x80000), addi(12, 12, 1 + 8),      # x12 = 2^31 + 1 + 8 (sw commits 8 after lw)
                 lw(13, 11, 0x200), add(13, 13, 12), sw(13, R_PORT, P.OUT_AT))
    m, tr = run(prog(lui(11, 0x20000), words), 300)
    c = commit_cycle(P.OUT_AT)
    t = next(r.mem_wdata for r in RETIRES if r.mem_wmask and r.mem_addr == BASE + P.OUT_AT)
    assert (c - t) & M32 == 0x7FFF_FFFF
    assert edges(tr, 0) == [(c + 1, 1)]
    assert m.ports.ports[0].late == 1


# ------------------------------------------------------------------------- GPIO aliases
def test_gpio_set_clear_aliases():
    words = [lui(11, 0x20000),
             *li(5, 0x0F0F0), sw(5, 11, 0x100),
             *li(5, 0x00F01), sw(5, 11, GPIO_OUT_SET & 0xFFF),   # -> 0x0FFF1
             lw(1, 11, 0x100),
             *li(5, 0x000F0), sw(5, 11, GPIO_OUT_CLR & 0xFFF),   # -> 0x0FF01
             lw(2, 11, 0x100),
             *li(5, 0xFFFFF), sb(5, 11, (GPIO_OUT_CLR & 0xFFF) + 1),   # clears bits 8..15
             lw(3, 11, 0x100),
             *li(5, 0xA5), sw(5, 11, GPIO_OE_SET & 0xFFF), lw(4, 11, 0x104),
             *li(5, 0x0F), sh(5, 11, GPIO_OE_CLR & 0xFFF), lw(6, 11, 0x104),
             lw(7, 11, GPIO_OUT_SET & 0xFFF),                     # write-only: reads 0
             *li(5, 0xFFFF_FFFF), sw(5, 11, GPIO_OUT_SET & 0xFFF), lw(8, 11, 0x100),
             EBREAK]
    m = Machine()
    m.load_imem(words)
    m.enable(1)
    for _ in range(400):
        m.step()
    r = m.regs[0]
    assert m.status[0] == HALT_EBREAK
    assert (r[1], r[2], r[3]) == (0x0FFF1, 0x0FF01, 0x00001)
    assert (r[4], r[6]) == (0xA5, 0xA0)
    assert r[7] == 0 and r[8] == 0xFFFFF                 # only the 20 pins exist


def test_gpio_set_applies_at_end_of_cycle():
    m = Machine()
    m.load_imem([lui(11, 0x20000), addi(5, 0, 1 << 3), sw(5, 11, GPIO_OUT_SET & 0xFFF), EBREAK])
    m.enable(1)
    seen = []
    for _ in range(20):
        m.step()
        seen.append(m.gpio_out)
    c = seen.index(8)                                   # cycle index of the first step after
    rets = []
    m2 = Machine()
    m2.load_imem([lui(11, 0x20000), addi(5, 0, 1 << 3), sw(5, 11, GPIO_OUT_SET & 0xFFF), EBREAK])
    m2.enable(1)
    for _ in range(20):
        rets += m2.step()
    st = next(x for x in rets if x.mem_wmask)
    assert c == st.cycle                                 # applied at the end of the W cycle


def test_two_threads_share_gpio_without_races():
    # thread 0 toggles bit 0, thread 1 toggles bit 1, each 20 times via SET/CLR; with plain
    # read-modify-write of GPIO_OUT one thread's write could undo the other's
    def toggler(bit, other_base):
        w = [lui(11, 0x20000), addi(6, 0, 1 << bit), addi(13, 0, 20)]
        loop = [sw(6, 11, GPIO_OUT_SET & 0xFFF), sw(6, 11, GPIO_OUT_CLR & 0xFFF),
                addi(13, 13, -1)]
        w += loop + [0]   # placeholder for bne
        w[-1] = __import__("metronome.enc", fromlist=["bne"]).bne(13, 0, -4 * len(loop))
        w += [sw(6, 11, GPIO_OUT_SET & 0xFFF), EBREAK]
        return w
    m = Machine()
    t0, t1 = toggler(0, 0), toggler(1, 0)
    m.load_imem(t0)
    m.load_imem(t1, base=256)
    m.start_pc = [0, 256, 0, 0]
    m.enable(3)
    seen = set()
    for _ in range(2000):
        m.step()
        seen.add(m.gpio_out)
    assert m.status[:2] == [HALT_EBREAK, HALT_EBREAK]
    assert m.gpio_out == 3 and seen >= {0, 1, 2, 3}


# ------------------------------------------------------------------------- shared programs
# Thread-0 programs (the caller's wrapper sets x9 = port 0 base; x11 = MMIO base is set here)
# with their input schedules, for the GPU cross-check (test_gpu_iss.py) and the RTL lockstep
# (test/test_core_ports.py).
def _uart_inputs(t0, Pd, byte, pin=16):
    frame = [0] + [(byte >> i) & 1 for i in range(8)] + [1]
    inp = {0: 1 << pin}
    for i, b in enumerate(frame):
        inp[t0 + i * Pd] = b << pin
    return inp


def _uart_two(Pd):
    a = _uart_inputs(300, Pd, 0x5A)
    b = _uart_inputs(300 + 10 * Pd, Pd, 0xC3)       # back to back, no idle gap
    a.update({k: v for k, v in b.items() if k})
    return a


PLAN3_PROGRAMS = {
    "soe_fall": (prog(setreg(P.PERIOD, 10), setreg(P.WIDTH, 4), setreg(P.CFG, cfg(out=0, inp=15, lsb=1)),
                      setreg(P.WAIT, P.WAIT_FALL | P.WAIT_START), setreg(P.TX, 0b0110),
                      lw(5, R_PORT, P.EVENT_TIME), lw(6, R_PORT, P.STATUS)),
                 {0: 1 << 15, 301: 0}),
    "soe_uart_rx": (prog(setreg(P.PERIOD, 40), setreg(P.WIDTH, 9), setreg(P.CFG, cfg(inp=16, lsb=1, idle=1)),
                         setreg(P.WAIT, P.WAIT_FALL | P.WAIT_START), setreg(P.TX, 0),
                         lw(5, R_PORT, P.RX),
                         setreg(P.WAIT, P.WAIT_FALL | P.WAIT_START), setreg(P.TX, 0),
                         lw(6, R_PORT, P.RX), lw(7, R_PORT, P.STATUS)),
                    _uart_two(40)),
    "soe_commit_cycle": (prog(setreg(P.PERIOD, 20), setreg(P.WIDTH, 2),
                              setreg(P.CFG, cfg(out=0, inp=15, idle=1)),
                              setreg(P.WAIT, P.WAIT_LOW | P.WAIT_START), setreg(P.TX, 0),
                              lw(5, R_PORT, P.EVENT_TIME)), None),
    "soe_timeout_hold": (prog(setreg(P.PERIOD, 5), setreg(P.WIDTH, 3), setreg(P.CFG, cfg(out=0, inp=15)),
                              setreg(P.WAIT, P.WAIT_RISE | P.WAIT_START | 4 << 16), setreg(P.TX, 0b111),
                              lw(5, R_PORT, P.EVENT_TIME), lw(6, R_PORT, P.STATUS),
                              setreg(P.START_AT, 400), lw(7, R_PORT, P.STATUS)), None),
    "soe_wait_ends_hold": (prog(setreg(P.PERIOD, 5), setreg(P.WIDTH, 2), setreg(P.CFG, cfg(out=0, inp=15)),
                                setreg(P.WAIT, P.WAIT_RISE | P.WAIT_START), setreg(P.TX, 0b11),
                                lw(6, R_PORT, P.STATUS), setreg(P.WAIT, P.WAIT_RISE | 2 << 16)), None),
    "soe_late_word": (prog(setreg(P.PERIOD, 2), setreg(P.WIDTH, 2), setreg(P.CFG, cfg(out=0, inp=15)),
                           setreg(P.WAIT, P.WAIT_LOW | P.WAIT_START), lw(5, R_PORT, P.EVENT_TIME),
                           addi(6, 0, 0), setreg(P.TX, 0b11)), None),
    "soe_start_at_cancels": (prog(setreg(P.PERIOD, 4), setreg(P.WIDTH, 2), setreg(P.CFG, cfg(out=0, inp=15)),
                                  setreg(P.WAIT, P.WAIT_RISE | P.WAIT_START), setreg(P.START_AT, 300),
                                  setreg(P.TX, 0b11), lw(5, R_PORT, P.EVENT_TIME)),
                             {0: 0, 200: 1 << 15}),
    "status_wait_armed": (prog(setreg(P.CFG, cfg(inp=15)), lw(4, R_PORT, P.STATUS),
                               setreg(P.WAIT, P.WAIT_RISE), lw(5, R_PORT, P.STATUS),
                               lw(6, R_PORT, P.EVENT_TIME), lw(7, R_PORT, P.STATUS),
                               setreg(P.WAIT, P.WAIT_RISE | 1 << 16), lw(8, R_PORT, P.EVENT_TIME),
                               lw(1, R_PORT, P.STATUS)), {0: 0, 300: 1 << 15}),
    "out_at_wrap_edge": (prog(lui(11, 0x20000), setreg(P.CFG, cfg(out=0)), setreg(P.OUT_VAL, 1),
                              lui(12, 0x80000), addi(12, 12, 1 + 8),
                              lw(13, 11, 0x200), add(13, 13, 12), sw(13, R_PORT, P.OUT_AT),
                              setreg(P.OUT_VAL, 0),
                              lui(12, 0x80000), addi(12, 12, 8),     # one earlier: 2^31 ahead
                              lw(13, 11, 0x200), add(13, 13, 12), sw(13, R_PORT, P.OUT_AT),
                              lw(5, R_PORT, P.STATUS)), None),
    "gpio_alias": (prog(lui(11, 0x20000),
                        li(5, 0x0F0F0), sw(5, 11, 0x100),
                        li(5, 0x00F01), sw(5, 11, 0x110), lw(1, 11, 0x100),
                        li(5, 0x000F0), sw(5, 11, 0x114), lw(2, 11, 0x100),
                        li(5, 0xFFFFF), sb(5, 11, 0x115), lw(3, 11, 0x100),
                        li(5, 0xA5), sw(5, 11, 0x118), lw(4, 11, 0x104),
                        li(5, 0x0F), sh(5, 11, 0x11C), lw(6, 11, 0x104),
                        lw(7, 11, 0x110),
                        li(5, 0x7FFFF), sw(5, 11, 0x110), lw(8, 11, 0x100)), None),
}


def test_shared_programs_run():
    w, inp = PLAN3_PROGRAMS["soe_uart_rx"]
    m, tr = run(w, 1500, inp)
    assert m.status[0] == HALT_EBREAK
    assert (m.regs[0][5], m.regs[0][6]) == (0x5A | 1 << 8, 0xC3 | 1 << 8)
    assert m.regs[0][7] & 0x480 == 0                    # not late, no WAIT armed
    m, tr = run(PLAN3_PROGRAMS["out_at_wrap_edge"][0], 400)
    assert m.status[0] == HALT_EBREAK and m.ports.ports[0].oat_pending
    assert m.ports.ports[0].out_level == 1
    m, _ = run(PLAN3_PROGRAMS["gpio_alias"][0], 600)
    assert m.status[0] == HALT_EBREAK
    assert [m.regs[0][i] for i in (1, 2, 3, 4, 6, 7, 8)] == [0x0FFF1, 0x0FF01, 0x00001, 0xA5,
                                                            0xA0, 0, 0x7FFFF]
