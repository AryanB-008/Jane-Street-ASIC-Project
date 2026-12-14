"""NEC infrared remote in C on the full chip (sw/examples/nec_remote.c, sw/lib/nec_ir.c).

Thread 0 sends NEC frames + repeat codes on uo_out[2] (port 0: 38 kHz carrier, duty 1/3);
thread 1 decodes the demodulated IR receiver output on uio[4] from edge-capture time stamps
(port 1, sniffer). Test bench models (test/models/nec_ir.py): an IR receiver module that
watches the LED pin and drives uio[4] (so the chip hears itself: loopback between the two
threads), and a remote control that drives uio[4] directly. Independent checks:
1. the program's results (decoded events, LATE flags, frame start times);
2. the receiver module model: carrier frequency and duty on every pulse, every burst start
   exactly on the 562.5 us grid from the leader (cycle exact), burst lengths, the 108 ms
   repeat spacing, and its own NEC decode with +-10% limits;
3. sigrok's ir_nec decoder on the LED pin (with its carrier demodulator, cd_freq=38000) and on
   the demodulated line, from VCDs written with a real-time base (60 MHz chip clock);
4. the remote model -> chip direction with +-8% / +-4% timing jitter on every mark and space,
   extended (16-bit) addresses, repeat codes and a broken frame (counted as bad).
test_nec_realtime runs at real speed (frame + repeat code: 120 ms = 7.2 M cycles, ~15 min);
the others run the same code with every time divided by 16 (U = 2109 cycles, carrier 33x3).
Run: make -C test TB=tb TESTS=test_nec_ir WAVES=0 SIM_BUILD=sim_build/rtl_nec [COCOTB_TEST_FILTER=...]
"""
import os
import random

import cocotb
from cocotb.triggers import ClockCycles

from system_util import setup, wait_status
from models.nec_ir import IrReceiverModule, NecRemote, nec_raw
from models.pins import Pin
from sigrok_decode import PinRecorder, decode, sigrok_available
from test_protocols import CLK_NS, PadRecorder, Program
from test_sniff import now_offset

ST_EBREAK = 2
F_CLK = 60e6
UNIT, PC = 33750, 526                     # 562.5 us, a third of a 38.02 kHz period
SEED = int(os.environ.get("PROTO_SEED", "1"))
NEC_FRAME, NEC_REPEAT = 1, 2

assert sigrok_available(("ir_nec",)), "sigrok-cli with the ir_nec decoder is required"


def recorder(signals, scale):
    rec = PadRecorder(signals)
    rec.rec = PinRecorder(clock_period_ns=round(1e3 / 60 * scale, 6))   # real-time base
    return rec


def sigrok_nec(vcd, sig, polarity, cd_freq=0):
    """[(kind, addr, cmd)] from sigrok's ir_nec (fields row) + its warnings."""
    opts = {"polarity": polarity}
    if cd_freq:
        opts["cd_freq"] = cd_freq
    ch = {"ir": sig}
    fields = decode(vcd, "ir_nec", ch, opts, annotation="addr:cmd:repeat-code")
    warn = decode(vcd, "ir_nec", ch, opts, annotation="warnings")
    out = []
    for a in fields:
        t = a.text
        if t.startswith("Address: "):
            out.append(["frame", int(t.split(": ")[1], 16), None])
        elif t.startswith("Command: ") and out:
            out[-1][2] = int(t.split(": ")[1], 16)
        elif t.startswith("Repeat"):
            out.append(["repeat", None, None])
    return [tuple(x) for x in out], [a.text for a in warn]


async def start_prog(dut, scale, frames, n_rep, n_expect, max_wait=0):
    ld = await setup(dut, div=4)
    prog = Program(ld, "nec_remote")
    await prog.load()
    for k, v in (("unit", UNIT // scale), ("pc", PC // scale), ("n_tx", len(frames)),
                 ("n_rep", n_rep), ("n_expect", n_expect), ("max_wait", max_wait)):
        await prog.set(k, v)
    for i, (a, c) in enumerate(frames):
        await prog.set("tx_addr", a, i)
        await prog.set("tx_cmd", c, i)
    return ld, prog


async def events(prog):
    n = await prog.get("n_ev")
    ev = []
    for i in range(n):
        k = await prog.get("ev_kind", i)
        if k == NEC_FRAME:
            ev.append(("frame", await prog.get("ev_raw", i), await prog.get("ev_valid", i)))
        else:
            ev.append(("repeat", None, None))
    return ev


async def run_loopback(dut, scale, frames, n_rep, budget):
    # the program gives up waiting for its receiver 20 U after the last burst (so a missed
    # event fails the checks below instead of hanging the test)
    ld, prog = await start_prog(dut, scale, frames, n_rep, len(frames) + n_rep,
                                max_wait=20 * UNIT // scale)
    unit, pc = UNIT // scale, PC // scale
    mod = IrReceiverModule((dut.uo_out, 2), (dut.uio_in, 4), unit, cycle_ns=CLK_NS,
                           carrier=3 * pc).start()
    rec = recorder({"led": Pin((dut.uo_out, 2)), "ir": Pin((dut.uio_in, 4))}, scale).start()
    off = await now_offset(dut)
    await ld.run(1)
    await ClockCycles(dut.clk, budget)
    s = await wait_status(ld, lambda s: s[0] == ST_EBREAK, timeout_frames=3000)
    vcd = rec.stop(f"nec_loop_s{scale}")
    assert s[0] == ST_EBREAK
    # the receiver thread never ends, and DMEM is only readable over the debug port while no
    # thread runs (reads return 0 otherwise): halt it first
    await ld.halt()
    g = prog.get
    assert await g("done") == 0x600D
    nk = len(frames) + n_rep
    assert [await g("tx_result", i) for i in range(nk)] == [0] * nk
    starts = [await g("tx_start", i) for i in range(nk)]
    got_ev = await events(prog)
    dut._log.info("chip events %s, n_bad %d", got_ev, await g("n_bad"))
    assert await g("n_bad") == 0
    raws = [nec_raw(a, c) for a, c in frames]
    exp = [("frame", r, 1 | (2 if a > 0xFF else 0)) for r, (a, c) in zip(raws, frames)]
    exp += [("repeat", None, None)] * n_rep
    assert got_ev == exp

    # the receiver module's analysis of the LED pin
    bursts, ev, errs = mod.analyze()
    assert errs == [], errs[:5]
    assert [(k, r) for _, k, r in ev] == [(k, r) for k, r, _ in exp]
    assert mod.carrier_periods == {3 * pc}, mod.carrier_periods
    assert mod.on_times == {pc}, mod.on_times
    n_bit, n_lead = unit // (3 * pc), 16 * unit // (3 * pc)
    # every burst starts exactly on the grid from its leader; lengths are whole periods
    pad = [(t + off + 1) & 0xFFFF_FFFF for t in starts]
    i = 0
    for k, (t_led, kind, raw) in enumerate(ev):
        assert t_led == pad[k], (k, t_led, pad[k])
        if kind == "frame":
            grid = [0, 24]
            for b in range(32):
                grid.append(grid[-1] + (4 if (raw >> b) & 1 else 2))
            nb = 34
        else:
            grid, nb = [0, 20], 2
        for j in range(nb):
            st, en, pulses = bursts[i + j]
            assert st == t_led + grid[j] * unit, (k, j, st - t_led)
            assert pulses == (n_lead if j == 0 else n_bit), (k, j, pulses)
            assert en - st == (pulses - 1) * 3 * pc + pc
        i += nb
    assert i == len(bursts)
    # repeat codes every 108 ms (192 U) after the previous start
    for k in range(len(frames), nk):
        assert ev[k][0] - ev[k - 1][0] == 192 * unit
    # the chip's own receiver: leader time stamps (uio[4] synchronizer: 2-3 cycles)
    rx_t = [await g("ev_time", i) for i in range(nk)]
    falls = [t for t, v in mod.out_edges if v == 0]
    assert len(falls) == len(bursts)
    leader_falls = []
    j = 0
    for k, (_, kind, _) in enumerate(ev):
        leader_falls.append(falls[j])
        j += 34 if kind == "frame" else 2
    for t, f in zip(rx_t, leader_falls):
        assert 1 <= (t + off) - f <= 4, ((t + off) - f)

    # sigrok on the LED (carrier demodulated by sigrok) and on the receiver output
    # (sigrok knows only standard NEC: an extended address is an "Address# error" for it and
    # it drops the rest of that frame)
    want = [("frame", a & 0xFF, None if a > 0xFF else c) for a, c in frames]
    want += [("repeat", None, None)] * n_rep
    want_warn = ["Address# error: 0x%04X" % a for a, c in frames if a > 0xFF]
    got, warn = sigrok_nec(vcd, "led", "active-high", cd_freq=38000)
    dut._log.info("sigrok LED: %s warnings %s", got, warn)
    assert (got, warn) == (want, want_warn)
    assert sigrok_nec(vcd, "ir", "active-low") == (want, want_warn)
    return ev


@cocotb.test()
async def test_nec_realtime(dut):
    """One frame + one repeat code, real time (60 MHz): 120 ms of chip time."""
    rng = random.Random(SEED * 101)
    frames = [(rng.randrange(256), rng.randrange(256))]
    await run_loopback(dut, 1, frames, 1, budget=7_250_000)


@cocotb.test()
async def test_nec_loopback_scaled(dut):
    """Three frames (one extended address) + two repeat codes, every time / 16."""
    rng = random.Random(SEED * 103)
    frames = [(rng.randrange(256), rng.randrange(256)), (0x1234 | 0x100, rng.randrange(256)),
              (0x00, 0xFF)]
    await run_loopback(dut, 16, frames, 2, budget=(3 + 2) * 192 * UNIT // 16)


@cocotb.test()
async def test_nec_remote_to_chip(dut):
    """The remote model sends with +-8% (then +-4%) jitter: frames, extended address, repeats, and a
    broken frame (bit space of 6 U) that must count as bad and not as a frame."""
    scale = 16
    unit = UNIT // scale
    rng = random.Random(SEED * 107)
    ld, prog = await start_prog(dut, scale, [], 0, 6)
    remote = NecRemote((dut.uio_in, 4), unit, cycle_ns=CLK_NS).start()
    rec = recorder({"ir": Pin((dut.uio_in, 4))}, scale).start()
    await ld.run(1)
    await ClockCycles(dut.clk, 5000)        # receiver armed (DMEM is not readable now)
    a1, c1 = rng.randrange(256), rng.randrange(256)
    r1, r2, r3 = nec_raw(a1, c1), nec_raw(0xBEEF, 0x42), nec_raw(0x10, 0x20)
    await remote.idle(10)
    await remote.send(r1, 0.08, rng)
    await remote.idle(40)
    await remote.repeat(0.08, rng)
    await remote.idle(170)
    await remote.repeat(0.08, rng)
    await remote.idle(100)
    bad = [(16, 8)] + [(1, 1)] * 5 + [(1, 6)] + [(1, 1)] * 26 + [(1, 0)]
    await remote.send_bits(bad)
    await remote.idle(100)
    await remote.send(r2, 0.04, rng)          # within sigrok's +-5% from here on
    await remote.idle(100)
    await remote.send(r3, 0.04, rng)
    await remote.idle(10)
    await remote.repeat(0.04, rng)
    await remote.idle(10)
    s = await wait_status(ld, lambda s: s[0] == ST_EBREAK, timeout_frames=3000)
    vcd = rec.stop("nec_remote")
    assert s[0] == ST_EBREAK
    await ld.halt()                           # see run_loopback()
    assert await events(prog) == [("frame", r1, 1), ("repeat", None, None),
                                  ("repeat", None, None), ("frame", r2, 3), ("frame", r3, 1),
                                  ("repeat", None, None)]
    assert await prog.get("n_bad") >= 1
    assert await prog.get("ev_addr", 3) == 0xBEEF and await prog.get("ev_cmd", 3) == 0x42
    got, warn = sigrok_nec(vcd, "ir", "active-low")
    dut._log.info("sigrok: %s warnings %s", got, warn)
    # sigrok's ir_nec allows only +-5% on every length and knows no extended addresses; it
    # also needs a clean run-in after the broken frame. So it is checked on the end of the
    # trace only: the last standard frame and the repeat code (sent with +-4% jitter). The
    # +-8% part, the broken frame and the extended address are checked by the chip's own
    # results above (sigrok gives warnings or wrong bytes there; that is expected).
    assert got[-2:] == [("frame", 0x10, 0x20), ("repeat", None, None)], got
