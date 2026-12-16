"""Edge capture ("sniffer", Plan 3 Task 2) in the ISS: CFG[30] = SNIFF pushes
(level << 31) | NOW[30:0] into the RX FIFO for every change of the port's in pin."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from metronome.enc import li, lw, sw, addi, jal, EBREAK  # noqa: E402
from metronome.iss import Machine, DMEM_BASE  # noqa: E402
from metronome import ports as P  # noqa: E402
from test_ports import prog, cfg, setreg, run, edges, BASE, R_PORT  # noqa: E402

SNIFF = 1 << 30
R_PTR = 11


def word(level, n):
    return (level << 31) | (n & 0x7FFF_FFFF)


def sniff_on(pin, port=1, extra=0):
    """The documented sequence: select the pin with SNIFF clear, then set SNIFF."""
    c = cfg(inp=pin, en=0) | extra
    return prog(setreg(P.CFG, c, port=port), setreg(P.CFG, c | SNIFF, port=port))


def drain_loop(port=1):
    """Forever: pop the port's RX FIFO into DMEM (x11 walks up from DMEM_BASE)."""
    return prog(li(R_PTR, DMEM_BASE), lw(5, R_PORT, P.RX + 0x100 * port), sw(5, R_PTR, 0),
                addi(R_PTR, R_PTR, 4), jal(0, -12))


def captured(m):
    out = []
    for w in m.dmem:
        if w == 0:
            break
        out.append(w)
    return out


def test_loopback_capture_matches_pad_edges():
    """Port 0 shifts a UART-like frame out on uo_out[0]; port 1 (capture only, ENABLE = 0)
    sniffs pin 0. Every mux-output change is one word, timed to the cycle (the registered pad
    shows it one cycle later)."""
    m, tr = run(prog(sniff_on(0),
                     setreg(P.PERIOD, 5), setreg(P.WIDTH, 12),
                     setreg(P.CFG, cfg(out=0, lsb=1, idle=1)), setreg(P.START_AT, 200),
                     setreg(P.TX, 0xA5C), drain_loop()), 600)
    e = edges(tr, 0)
    got = captured(m)
    assert got == [word(v, n) for n, v in e]
    assert len(got) >= 6
    assert word(0, 200) in got              # first bit (0) of the transfer, exactly at t0
    assert got[0] == word(1, e[0][0])       # the idle level set by CFG is captured too
    assert m.ports.ports[1].rx_overflow == 0


def test_external_pin_exact_times_and_no_cross_talk():
    inputs = {0: 0, 150: 1 << 9, 153: 0, 154: 1 << 9, 300: (1 << 9) | (1 << 10), 400: 1 << 10}
    m, _ = run(prog(sniff_on(9), drain_loop()), 600, inputs)
    # pin 10 changes at 300 but is not this port's pin; one-cycle pulses are both captured
    assert captured(m) == [word(1, 150), word(0, 153), word(1, 154), word(0, 400)]


def test_enabling_sniff_on_a_steady_pin_pushes_nothing():
    inputs = {0: 1 << 9, 500: 0}
    m, _ = run(prog(sniff_on(9), drain_loop()), 700, inputs)
    assert captured(m) == [word(0, 500)]
    # and before 500 the FIFO stayed empty: nothing was pushed by turning SNIFF on
    m, _ = run(prog(sniff_on(9)), 400, inputs)
    assert m.ports.ports[1].rxq == [] and m.ports.ports[1].rx_overflow == 0


def test_overflow_keeps_first_four_and_sets_flag():
    inputs = {0: 0}
    for i in range(7):
        inputs[200 + 10 * i] = ((i + 1) & 1) << 9
    m, _ = run(prog(sniff_on(9)), 400, inputs)
    p = m.ports.ports[1]
    assert p.rxq == [word(1, 200), word(0, 210), word(1, 220), word(0, 230)]
    assert p.rx_overflow == 1 and (p.status() >> 9) & 1


def test_overflow_flag_clears_by_w1c():
    """After the overflow, STATUS[9] stays set until software writes 1 to it."""
    inputs = {0: 0, 100: 1 << 9, 110: 0, 120: 1 << 9, 130: 0, 140: 1 << 9}
    m = Machine()
    m.load_imem(prog(li(R_PORT, BASE), sniff_on(9),
                     li(11, 0x2000_0000), li(10, 400), sw(10, 11, 0x204),     # WAIT_UNTIL 400
                     lw(6, R_PORT, P.STATUS + 0x100),
                     setreg(P.STATUS, 0x200, port=1), lw(7, R_PORT, P.STATUS + 0x100), EBREAK))
    m.enable(1)
    for c in range(600):
        if c in inputs:
            m.gpio_in = inputs[c]
        m.step()
    assert (m.regs[0][6] >> 9) & 1 == 1 and (m.regs[0][6] >> 3) & 7 == 4
    assert (m.regs[0][7] >> 9) & 1 == 0 and (m.regs[0][7] >> 3) & 7 == 4
    assert m.ports.ports[1].rxq == [word(1, 100), word(0, 110), word(1, 120), word(0, 130)]


def test_sniff_owns_the_rx_fifo_shifter_words_not_pushed():
    """A port that shifts a word out on pin 2 and reads pin 2 back: without SNIFF the RX FIFO
    gets the word, with SNIFF it gets the edges instead (TX unchanged)."""
    base = cfg(out=2, inp=2, lsb=1)
    body = [setreg(P.PERIOD, 4), setreg(P.WIDTH, 8), setreg(P.START_AT, 150)]
    m0, tr0 = run(prog(*body, setreg(P.CFG, base), setreg(P.TX, 0x96)), 300)
    assert m0.ports.ports[0].rxq == [0x96]
    m1, tr1 = run(prog(*body, setreg(P.CFG, base), setreg(P.CFG, base | SNIFF),
                       setreg(P.TX, 0x96)), 300)
    assert edges(tr1, 2) == edges(tr0, 2)
    e = edges(tr1, 2)
    assert m1.ports.ports[0].rxq == [word(v, n) for n, v in e][:4]
    assert m1.ports.ports[0].rx_overflow == (len(e) > 4)


def test_timestamp_is_now_low_31_bits_across_wrap():
    m = Machine()
    m.load_imem(prog(li(R_PORT, BASE), sniff_on(9), EBREAK))
    m.enable(1)
    m.now = 0xFFFF_FF00
    seen = []
    for c in range(600):
        if c == 300:
            m.gpio_in = 1 << 9
        if c == 301:
            seen.append(m.now - 1)
        m.step()
    n = (0xFFFF_FF00 + 300) & 0xFFFF_FFFF          # = 0x0000_002C: NOW wrapped
    assert m.ports.ports[1].rxq == [word(1, n)]
    m = Machine()
    m.load_imem(prog(li(R_PORT, BASE), sniff_on(9), EBREAK))
    m.enable(1)
    m.now = 0x7FFF_FF00
    for c in range(600):
        if c == 300:
            m.gpio_in = 1 << 9
        m.step()
    # NOW = 0x8000_002C: bit 31 of NOW is dropped, bit 31 of the word is the level
    assert m.ports.ports[1].rxq == [(1 << 31) | 0x2C]


def test_cfg_bit30_reads_back_and_undefined_bits_still_dropped():
    m, _ = run(prog(setreg(P.CFG, 0xFFFF_FFFF), lw(5, R_PORT, P.CFG)), 200)
    assert m.regs[0][5] == 0xC07F_FFFF          # [22:21] EXTCLK, FRAME since Plan 3 Task 3


def test_random_port_programs_exercise_sniff():
    """The random generator (rgen_ports) turns SNIFF on, captures edges, overflows, and
    sniffs with the port disabled (capture only)."""
    from metronome.rgen_ports import gen_port_program
    from test_rgen_ports import run as run_prog
    flags = set()

    def watch(m):
        for pt in m.ports.ports:
            if P.cfg_sniff(pt.cfg):
                flags.add("on")
                if pt.rxq and pt.rxq[-1] >> 31 in (0, 1) and not pt.busy:
                    flags.add("words")
                if pt.rx_overflow:
                    flags.add("overflow")
                if not P.cfg_enable(pt.cfg):
                    flags.add("capture_only")
                if pt.busy:
                    flags.add("while_busy")

    for seed in range(40):
        run_prog(gen_port_program(seed), watch=watch)
    assert flags >= {"on", "words", "overflow", "capture_only", "while_busy"}, flags


# ------------------------------------------------------------------ the C demo on the ISS
def _run_sniff_demo(period, text=None, max_cycles=400_000):
    from test_sw import build
    from metronome.elf import load_elf, symbol
    elf = build("sniff")
    im, dm, entry = load_elf(elf)
    m = Machine()
    m.load_imem(im)
    m.load_dmem(dm)
    m.dmem[(symbol(elf, "period") - DMEM_BASE) // 4] = period
    if text is not None:                      # NUL-terminated, at most 31 bytes
        a = symbol(elf, "text") - DMEM_BASE
        for i, b in enumerate(text + b"\0"):
            w = (a + i) // 4
            sh = 8 * ((a + i) % 4)
            m.dmem[w] = (m.dmem[w] & ~(0xFF << sh)) | (b << sh)
    m.start_pc[0] = entry
    m.enable(1)
    pad, last = [], 0
    for _ in range(max_cycles):
        now = m.now
        m.step()
        v = m.pad_out_val & 1                  # the registered pad uo_out[0] in cycle `now`
        if v != last:
            pad.append((now, v))
            last = v
        if all(s != 0 for s in m.status) and all(f is None for f in m._inflight):
            break
    else:
        raise TimeoutError("sniff demo did not finish")

    def var(name, i=0):
        return m.dmem[(symbol(elf, name) - DMEM_BASE) // 4 + i]

    def var_bytes(name, n):
        a = symbol(elf, name) - DMEM_BASE
        return bytes((m.dmem[(a + i) // 4] >> (8 * ((a + i) % 4))) & 0xFF for i in range(n))
    return m, pad, var, var_bytes


def check_demo(period, text=None):
    m, pad, var, var_bytes = _run_sniff_demo(period, text)
    n = var("n_edges")
    got = [var("edges", i) for i in range(n)]
    assert var("overflowed") == 0 and var("stop_errors") == 0
    # every pad change, one cycle after the captured time, nothing more
    assert [(w & 0x7FFF_FFFF) + 1 for w in got] == [t for t, _ in pad]
    assert [w >> 31 for w in got] == [v for _, v in pad]
    sent = var_bytes("text", 32).split(b"\0")[0]
    assert text is None or sent == text
    assert var_bytes("decoded", var("n_decoded")) == sent, period


def test_c_demo_captures_every_pad_edge_and_decodes_text():
    for period in (64, 25, 37):
        check_demo(period)


def test_c_demo_worst_case_data():
    """0x55 / 0xAA toggle on every bit (10 edges per frame, back to back): P = 32 keeps up."""
    check_demo(32, b"\x55\xaa" * 12)          # 241 edges (buffer: 252)
    import random
    r = random.Random(7)
    check_demo(41, bytes(r.randrange(1, 256) for _ in range(24)))


def test_c_demo_too_fast_line_reports_overflow():
    m, pad, var, _ = _run_sniff_demo(4)
    assert var("overflowed") == 1
    assert var("n_edges") < len(pad)
