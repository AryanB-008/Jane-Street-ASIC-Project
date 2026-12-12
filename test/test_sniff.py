"""Edge capture on the full chip (Plan 3, Task 2): the chip records its own UART line.

sw/examples/sniff.c: thread 0 sends text over UART TX (port 0, uo_out[0]); thread 1 has port 1
capture every change of pin 0 (CFG[30] SNIFF) into DMEM as {level, NOW[30:0]} words, then
decodes them back into bytes in C. Checks, each independent:
1. the captured edges against the recorded pad waveform: same number, same levels, and each
   at exactly one cycle before the pad changed (pins 0..6 are captured at the pin-mux output,
   the pad register shows it one cycle later). NOW is mapped to simulation cycles by reading
   the chip's NOW counter once;
2. sigrok's UART decoder on the pad recording AND on a VCD rebuilt from the captured edges
   alone: both give the text, with every byte at the same time (shifted by that one cycle);
3. the C decoder's bytes (from the edges, on the chip) and the UART device model's bytes;
4. a line too fast for the C loop sets RX_OVERFLOW (no edge lost silently), and the edges
   that were captured are still exact.
Run: make -C test TB=tb TESTS=test_sniff WAVES=0 SIM_BUILD=sim_build/rtl_sniff
"""
import os
import random

import cocotb
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge

from system_util import setup, wait_status
from models.pins import Pin
from models.uart import UartDevice
from sigrok_decode import PinRecorder, decode_uart, sigrok_available
from test_protocols import CLK_NS, VCD_DIR, PadRecorder, Program, cycle_now

ST_EBREAK = 2
SEED = int(os.environ.get("PROTO_SEED", "1"))

assert sigrok_available(("uart",)), "sigrok-cli with the uart decoder is required"


def extend(w, ref):
    """mt_sniff_time(): 32-bit time of a captured word, given a later NOW `ref`."""
    return (ref - ((ref - w) & 0x7FFF_FFFF)) & 0xFFFF_FFFF


async def now_offset(dut):
    """sim cycle - NOW, read once from the chip's NOW counter (constant after reset)."""
    await RisingEdge(dut.clk)
    await ReadOnly()
    off = cycle_now() - int(dut.user_project.u_top.now.value)
    await RisingEdge(dut.clk)
    return off


async def run_sniff(dut, P, text, expect_overflow=False):
    ld = await setup(dut, div=4)
    prog = Program(ld, "sniff")
    await prog.load()
    await prog.set("period", P)
    await prog.set_bytes("text", text + b"\0")
    dev = UartDevice(dut.clk, (dut.uo_out, 0), None, P).start()
    rec = PadRecorder({"tx": Pin((dut.uo_out, 0))}).start()
    off = await now_offset(dut)
    await ld.run(1)
    s = await wait_status(ld, lambda s: s[0] == ST_EBREAK and s[1] == ST_EBREAK,
                          timeout_frames=20000)
    assert s[0] == ST_EBREAK and s[1] == ST_EBREAK, s
    await ClockCycles(dut.clk, 2 * P)
    name = f"sniff_P{P}_{len(text)}"
    pad_vcd = rec.stop(name)

    n = await prog.get("n_edges")
    ref = await prog.get("t_ref")
    words = [await prog.get("edges", i) for i in range(n)]
    ovf = await prog.get("overflowed")
    cap = [(extend(w, ref), w >> 31) for w in words]
    pad = rec.rec.changes("tx")[1:]                       # changes after the first sample
    pad = [(c, int(v)) for c, v in pad]
    # the pad in NOW terms: a change seen at sim cycle c was the mux output of NOW c - off - 1
    pad_now = [((c - off - 1) & 0xFFFF_FFFF, v) for c, v in pad]
    if expect_overflow:
        assert ovf == 1
        assert n < len(pad_now)
        # every captured word is a real pad edge at its exact time, in order
        assert all(e in pad_now for e in cap) and cap == sorted(cap)
        return
    # oracle 1: every pad change, exactly, nothing more
    assert ovf == 0
    assert cap == pad_now, (cap[:6], pad_now[:6])

    # oracle 2: sigrok on the pad recording and on the edges alone
    r = PinRecorder(["tx"], clock_period_ns=CLK_NS)
    r.record(cap[0][0] - 10 * P, {"tx": 0})
    for t, v in cap:
        r.record(t, {"tx": v})
    os.makedirs(VCD_DIR, exist_ok=True)
    cap_vcd = r.write_vcd(os.path.join(VCD_DIR, f"{name}_captured.vcd"),
                          end_cycle=cap[-1][0] + 12 * P)   # past the last stop bit
    d_pad = decode_uart(pad_vcd, tx="tx", bit_cycles=P)["tx"]
    d_cap = decode_uart(cap_vcd, tx="tx", bit_cycles=P)["tx"]
    # (the line idles low before UART init: the decoders see that rising edge as noise only)
    assert bytes(b.value for b in d_pad) == text, d_pad
    assert bytes(b.value for b in d_cap) == text, d_cap
    # same bytes at the same relative times (sigrok counts samples from each file's start)
    diffs = {a.start - b.start for a, b in zip(d_pad, d_cap)}
    assert len(diffs) == 1, diffs

    # oracle 3: the chip's own decode, and the device model
    nd = await prog.get("n_decoded")
    assert await prog.get_bytes("decoded", nd) == text
    assert await prog.get("stop_errors") == 0
    assert dev.received == text
    assert not dev.errors and dev.glitches == 0
    return cap


@cocotb.test()
async def test_sniff_text(dut):
    await run_sniff(dut, 64, b"Sniffed by Metronome!\r\n")


@cocotb.test()
async def test_sniff_random(dut):
    r = random.Random(SEED)
    for P in (32, 47):
        await run_sniff(dut, P, bytes(r.randrange(1, 256) for _ in range(20)))


@cocotb.test()
async def test_sniff_worst_case_data(dut):
    await run_sniff(dut, 32, b"\x55\xaa" * 12)


@cocotb.test()
async def test_sniff_overflow(dut):
    await run_sniff(dut, 6, b"\x55\xaa\x55\xaa", expect_overflow=True)
