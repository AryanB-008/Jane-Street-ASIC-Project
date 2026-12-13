"""DMX512 transmitter in C on the full chip, at real E1.11 timing for a 60 MHz chip.

sw/examples/dmx_frames.c sends three packets on uo_out[1] (port 0): a full one (start code 0,
512 slots), then two short ones (start code 0x17, then 0) that the driver must pad to the
1204 us minimum BREAK-to-BREAK time. Independent checks:
1. the program's own results in DMEM (no LATE, BREAK times);
2. the DMX512 receiver model (test/models/dmx512_rx.py): E1.11 receiver timing (BREAK >= 88
   us, MAB >= 8 us, BREAK to BREAK >= 1204 us, every edge on the 4 us bit grid, stop bits),
   plus exact values: BREAK 120.000 us, MAB 12.000 us, no gap between slots, every slot;
3. sigrok's dmx512 decoder on the pad recording (written with a 60 MHz time base, so sigrok
   judges real time), one slice per packet: BREAK, MAB, start code and every slot value, no
   errors;
4. the BREAK times the program reports (NOW) against the pad edges (pad = NOW + offset + 1).
Simulation: 1.5 M cycles (25 ms of chip time).
Run: make -C test TB=tb TESTS=test_dmx512 WAVES=0 SIM_BUILD=sim_build/rtl_dmx512
"""
import os

import cocotb
from cocotb.triggers import ClockCycles

from system_util import setup, wait_status
from models.dmx512_rx import Dmx512Receiver
from models.pins import Pin
from sigrok_decode import PinRecorder, decode, sigrok_available
from test_protocols import CLK_NS, PadRecorder, Program
from test_sniff import now_offset

ST_EBREAK = 2
F_CLK = 60e6
REAL_NS = 16.666667          # VCD time unit for sigrok: one chip cycle at 60 MHz
SEED = int(os.environ.get("PROTO_SEED", "1"))

assert sigrok_available(("dmx512",)), "sigrok-cli with the dmx512 decoder is required"


def real_time_recorder(signals, cycle_ns=REAL_NS):
    rec = PadRecorder(signals)
    rec.rec = PinRecorder(clock_period_ns=cycle_ns)
    return rec


@cocotb.test()
async def test_dmx512_frames(dut):
    seed, mul, sc2, n_short = (0x5A + 17 * SEED) & 0xFF, 7, 0x17, 16
    ld = await setup(dut, div=4)
    prog = Program(ld, "dmx_frames")
    await prog.load()
    for k, v in (("seed", seed), ("mul", mul), ("sc2", sc2), ("n_short", n_short)):
        await prog.set(k, v)
    rx = Dmx512Receiver((dut.uo_out, 1), cycle_ns=CLK_NS, f_clk=F_CLK).start()
    rec = real_time_recorder({"dmx": Pin((dut.uo_out, 1))}).start()
    off = await now_offset(dut)
    await ld.run(1)
    await ClockCycles(dut.clk, 1_480_000)
    s = await wait_status(ld, lambda s: s[0] == ST_EBREAK, timeout_frames=4000)
    await ClockCycles(dut.clk, 2000)
    vcd = rec.stop("dmx512")
    assert s[0] == ST_EBREAK

    # 1. the program
    assert await prog.get("done") == 0x600D
    assert [await prog.get("result", i) for i in range(3)] == [0, 0, 0]
    t_break = [await prog.get("t_break", i) for i in range(3)]

    # 2. the receiver model
    full = bytes((i * mul + seed) & 0xFF for i in range(512))
    exp = [(0, full), (sc2, full[:n_short][::-1]), (0, bytes(255 - i for i in range(n_short)))]
    pk, errs = rx.decode()
    assert errs == [], errs[:5]
    assert [(p["start_code"], bytes(p["slots"])) for p in pk] == exp
    for p in pk:
        assert p["break_us"] == 120.0 and p["mab_us"] == 12.0, (p["break_us"], p["mab_us"])
        assert set(p["gaps"]) == {0}, set(p["gaps"])          # slots back to back
        # every slot exactly 44 us after the previous one
        st = p["slot_times"]
        assert {b - a for a, b in zip(st, st[1:])} == {2640}
        assert st[0] - p["t_break"] == 7200 + 720
    assert pk[0]["mbb_us"] > 1204 and pk[1]["mbb_us"] == 1205.0, (pk[0]["mbb_us"],
                                                                   pk[1]["mbb_us"])
    # 4. program's BREAK times = pad edges
    assert [p["t_break"] for p in pk] == [(t + off + 1) & 0xFFFF_FFFF for t in t_break]

    # 3. sigrok, one VCD slice per packet (real-time base). sigrok's dmx512 decoder
    # (libsigrokdecode 0.5.3) only looks for a new BREAK after 512 slots or a framing error,
    # so a short packet would hide the next one; each slice starts 100 cycles before its
    # BREAK, the line held at mark before that.
    for k, ((sc, sl), p) in enumerate(zip(exp, pk)):
        a = p["t_break"] - 100
        b = pk[k + 1]["t_break"] - 100 if k + 1 < len(pk) else rec.rec._last + 3000
        vcd_k = slice_vcd(rec.rec, a, b, vcd.replace(".vcd", f"_{k}.vcd"))
        ch = {"dmx": "dmx"}
        assert decode(vcd_k, "dmx512", ch, annotation="error") == []
        data = [int(a_.text.split(" / ")[0]) for a_ in
                decode(vcd_k, "dmx512", ch, annotation="data")]
        assert data == [sc] + list(sl), (k, data[:8])
        assert [a_.text for a_ in decode(vcd_k, "dmx512", ch, annotation="break:mab")] == \
            ["Break", "MAB"]


def slice_vcd(rec, a, b, path):
    """Cycles [a, b) of the recording, shifted to start at time 0 (sigrok samples a VCD from
    time 0, and would take the time before the first change as a long BREAK)."""
    out = PinRecorder(clock_period_ns=REAL_NS)
    out.record(0, {"dmx": "1"})
    for c, v in rec.changes("dmx"):
        if a < c < b:
            out.record(c - a, {"dmx": v})
    return out.write_vcd(path, end_cycle=b - a)
