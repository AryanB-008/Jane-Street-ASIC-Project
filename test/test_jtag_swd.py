"""JTAG and SWD hosts in C on the full chip (debug protocols, Plan 3 stretch).

Each test loads a C example (sw/examples/jtag_idcode.c, swd_mem.c) over the SPI load port,
starts it, and connects a far-end model (test/models/jtag_tap.py, swd_target.py) to the pads.
Independent checks:
- the program's own results in DMEM;
- the model's view (scan log / packet log, its memory, protocol errors, SWDIO contention);
- sigrok's jtag and swd decoders on a cycle-exact recording of the pads, compared with the
  model's log (state sequence, every IR/DR bit string, every SWD request/ACK/data word).

Pins: JTAG TCK uo_out[4], TDI uo_out[5], TMS uo_out[6], TDO uio[3] (ports 0 and 1);
SWD SWCLK uo_out[4], SWDIO uio[2] (port 0; the bench resolves SWDIO with a pull-up).
Run: make -C test TB=tb TESTS=test_jtag_swd WAVES=0 SIM_BUILD=sim_build/rtl_jtag_swd
"""
import os
import random

import cocotb
from cocotb.triggers import ClockCycles

from system_util import setup, wait_status
from models.jtag_tap import JtagChain, JtagTap
from models.pins import Pin
from models.swd_target import SwdTarget
from sigrok_decode import decode, sigrok_available
from test_protocols import PadRecorder, Program

ST_EBREAK = 2
SEED = int(os.environ.get("PROTO_SEED", "1"))

assert sigrok_available(("jtag", "swd")), "sigrok-cli with jtag/swd decoders is required"


def s32(v):
    return v - (1 << 32) if v & 0x8000_0000 else v


# ------------------------------------------------------------------------------- JTAG

# devices from TDI to TDO: "far" (IR 4 bits, like an ARM JTAG-DP), "near" (IR 5 bits)
FAR = dict(ir_len=4, idcode=0x4BA00477, idcode_ir=0xE)
NEAR = dict(ir_len=5, idcode=0x06413041, idcode_ir=0x01)

SIGROK_STATE = {
    "TLR": "TEST-LOGIC-RESET", "RTI": "RUN-TEST/IDLE", "SELDR": "SELECT-DR-SCAN",
    "CAPDR": "CAPTURE-DR", "SHDR": "SHIFT-DR", "EX1DR": "EXIT1-DR", "PAUDR": "PAUSE-DR",
    "EX2DR": "EXIT2-DR", "UPDDR": "UPDATE-DR", "SELIR": "SELECT-IR-SCAN",
    "CAPIR": "CAPTURE-IR", "SHIR": "SHIFT-IR", "EX1IR": "EXIT1-IR", "PAUIR": "PAUSE-IR",
    "EX2IR": "EXIT2-IR", "UPDIR": "UPDATE-IR",
}


def bits_lsb_first(words, n):
    return "".join(str((words[i // 32] >> (i % 32)) & 1) for i in range(n))


async def run_jtag(dut, P, pattern):
    ld = await setup(dut, div=4)
    prog = Program(ld, "jtag_idcode")
    await prog.load()
    await prog.set("period", P)
    await prog.set("pattern", pattern)
    far, near = JtagTap(**FAR), JtagTap(**NEAR)
    chain = JtagChain((dut.uo_out, 4), (dut.uo_out, 6), (dut.uo_out, 5), (dut.uio_in, 3),
                      [far, near]).start()
    rec = PadRecorder({"tck": Pin((dut.uo_out, 4)), "tdi": Pin((dut.uo_out, 5)),
                       "tms": Pin((dut.uo_out, 6)), "tdo": Pin((dut.uio_in, 3))}).start()
    await ld.run(1)
    s = await wait_status(ld, lambda s: s[0] == ST_EBREAK, timeout_frames=5000)
    await ClockCycles(dut.clk, 10)
    vcd = rec.stop(f"jtag_P{P}")
    assert s[0] == ST_EBREAK
    g = prog.get
    # the program's results
    assert await g("done") == 0x600D
    assert await g("late") == 0
    assert await g("ndev") == 2
    assert [await g("idcode", i) for i in range(2)] == [NEAR["idcode"], FAR["idcode"]]
    assert await g("ir_total") == 9
    assert await g("ir_capture") == 0b0001_00001     # near's 00001 first, then far's 0001
    assert await g("bypass_len") == 2
    assert await g("bypass_echo") == pattern
    assert await g("sel_bypass_bit") == 0
    assert await g("sel_idcode") == FAR["idcode"]
    assert await g("end_state") == 1                  # JTAG_IDLE
    # the chain model's view
    assert chain.errors == []
    assert far.ir == FAR["idcode_ir"] and near.ir == 0x1F
    assert chain.state == "RTI"
    kinds = [(k, len(i)) for k, i, _ in chain.scans]
    assert kinds == [("DR", 96), ("IR", 64), ("DR", 64), ("IR", 9), ("DR", 33)], kinds
    ids = bits_lsb_first([NEAR["idcode"], FAR["idcode"]], 64)
    assert chain.scans[0][1] == "1" * 96 and chain.scans[0][2] == ids + "1" * 32
    assert chain.scans[1][1] == "0" * 32 + "1" * 32
    assert chain.scans[2][2] == "00" + bits_lsb_first([pattern, 0], 62)
    assert chain.scans[3][1] == bits_lsb_first([0x1F | 0xE << 5], 9)
    assert chain.scans[4][2] == "0" + bits_lsb_first([FAR["idcode"]], 32)
    # the path from Pause-IR to Shift-DR is the shortest one (Exit2, Update, Select-DR, ...)
    st = chain.states
    i = max(k for k in range(len(st)) if st[k] == "PAUIR")
    assert st[i + 1:i + 6] == ["EX2IR", "UPDIR", "SELDR", "CAPDR", "SHDR"], st[i:i + 6]

    # sigrok: every state and every IR/DR bit string
    states = [a.text for a in decode(vcd, "jtag", {"tck": "tck", "tms": "tms", "tdi": "tdi",
                                                   "tdo": "tdo"}, annotation="states")]
    # sigrok starts in Run-Test/Idle, the model in Test-Logic-Reset; both are in TLR after
    # the five TMS=1 clocks of jtag_reset(). sigrok names the state left at each edge after
    # the first one.
    model = [SIGROK_STATE[x] for x in chain.states]
    assert states[4:] == model[4:-1], (states[:12], model[:12])
    strs = {}
    for cls in ("bitstring-tdi", "bitstring-tdo"):
        strs[cls] = [a.text for a in decode(vcd, "jtag", {"tck": "tck", "tms": "tms",
                                                          "tdi": "tdi", "tdo": "tdo"},
                                            annotation=cls)]
    exp_tdi = [f"{k} TDI: {i[::-1]} (0x{int(i[::-1], 2):x}), {len(i)} bits"
               for k, i, _ in chain.scans]
    exp_tdo = [f"{k} TDO: {o[::-1]} (0x{int(o[::-1], 2):x}), {len(o)} bits"
               for k, _, o in chain.scans]
    assert strs["bitstring-tdi"] == exp_tdi
    assert strs["bitstring-tdo"] == exp_tdo
    return rec


@cocotb.test()
@cocotb.parametrize(P=[8, 13, 40])
async def test_jtag_idcode(dut, P):
    """IDCODE scan, IR length, BYPASS chain test, IDCODE through a BYPASSed device."""
    rng = random.Random(SEED * 31 + P)
    pattern = rng.getrandbits(32) | 1
    rec = await run_jtag(dut, P, pattern)
    # TCK period and duty on the pads: every TCK high phase is P - P/2, low phases >= P/2
    ch = rec.rec.changes("tck")
    rises = [c for c, v in ch if v == "1"]
    falls = [c for c, v in ch if v == "0"]
    highs = {f - r for r, f in zip(rises, [f for f in falls if f > rises[0]])}
    assert highs == {P - P // 2}, highs
    # TMS and TDI never change on a TCK rising edge (they change at falling edges)
    for name in ("tms", "tdi"):
        for c, _ in rec.rec.changes(name)[1:]:
            assert c not in rises, (name, c)


# ------------------------------------------------------------------------------- SWD

DP_R = {0: "IDCODE", 4: "R CTRL/STAT", 8: "RESEND", 0xC: "RDBUFF"}
DP_W = {0: "W ABORT", 4: "W CTRL/STAT", 8: "W SELECT", 0xC: "W RESERVED"}


def sigrok_swd(vcd):
    """All swd decoder annotations, in order."""
    return [a.text for a in decode(vcd, "swd", {"swclk": "swclk", "swdio": "swdio"})]


def expected_swd(t, prefix):
    exp = list(prefix)
    for ap, rnw, a, ack, data in t.packets:
        exp.append(("R AP%x" % a if rnw else "W AP%x" % a) if ap else
                   (DP_R if rnw else DP_W)[a])
        exp.append(ack)
        if ack == "OK":
            exp.append("0x%08x" % data)
    return exp


async def run_swd(dut, P, ap_wait=0, corrupt_parity=0, skip_switch=0, rng=None):
    rng = rng or random.Random(P)
    ld = await setup(dut, div=4)
    prog = Program(ld, "swd_mem")
    await prog.load()
    addr = 0x2000_0000 + 4 * rng.randrange(0, 250)
    value = rng.getrandbits(32)
    for k, v in (("period", P), ("mem_addr", addr), ("mem_value", value),
                 ("skip_switch", skip_switch)):
        await prog.set(k, v)
    t = SwdTarget((dut.uo_out, 4), (dut.uio_out, 2), (dut.uio_oe, 2), (dut.uio_in, 2),
                  ap_wait=ap_wait, corrupt_parity=corrupt_parity).start()
    rec = PadRecorder({"swclk": Pin((dut.uo_out, 4)), "swdio": Pin((dut.uio_in, 2))}).start()
    await ld.run(1)
    s = await wait_status(ld, lambda s: s[0] == ST_EBREAK, timeout_frames=8000)
    await ClockCycles(dut.clk, 10)
    vcd = rec.stop(f"swd_P{P}_w{ap_wait}_p{corrupt_parity}_s{skip_switch}")
    assert s[0] == ST_EBREAK
    assert await prog.get("done") == 0x600D
    assert t.contention == [], t.contention[:5]
    assert t.errors == [], t.errors
    # every SWCLK high phase is P - P/2 cycles
    ch = rec.rec.changes("swclk")
    rises = [c for c, v in ch if v == "1"]
    falls = [c for c, v in ch if v == "0" and c > rises[0]]
    assert {f - r for r, f in zip(rises, falls)} == {P - P // 2}
    return prog, t, vcd, addr, value


@cocotb.test()
@cocotb.parametrize(P=[8, 12, 33])
async def test_swd_mem(dut, P):
    """JTAG-to-SWD, DPIDR, power-up, AP IDR, word write + read back, FAULT and recovery."""
    rng = random.Random(SEED * 37 + P)
    prog, t, vcd, addr, value = await run_swd(dut, P, rng=rng)
    g = prog.get
    assert t.selected and t.line_resets == 2
    assert s32(await g("rc_dpidr")) == 0 and await g("dpidr") == t.dpidr
    assert await g("parity_errors") == 0
    assert await g("pwr_polls") == t.pwrup_reads
    assert await g("ctrlstat") & 0xF000_0000 == 0xF000_0000
    assert await g("ap_idr") == t.ap_idr
    assert s32(await g("rc_write")) == 0 and s32(await g("rc_read")) == 0
    assert await g("readback") == value
    assert s32(await g("rc_fault")) == -2                        # SWD_ERR_FAULT
    assert await g("stat_fault") & 0x20 and not await g("stat_cleared") & 0x20
    assert s32(await g("rc_after")) == 0
    assert await g("readback2") == value ^ 0xFFFF_FFFF
    assert await g("waits") == 0
    assert t.mem == {addr: value, addr + 4: value ^ 0xFFFF_FFFF}
    acks = [p[3] for p in t.packets]
    assert acks.count("FAULT") == 1 and acks.count("WAIT") == 0
    # sigrok decodes the same packets the model saw
    assert sigrok_swd(vcd) == expected_swd(t, ["LINERESET", "JTAG->SWD", "LINERESET"])


@cocotb.test()
async def test_swd_wait_retry(dut):
    """The target answers WAIT to the first 3 AP accesses; the driver retries them."""
    prog, t, vcd, addr, value = await run_swd(dut, 12, ap_wait=3, rng=random.Random(SEED * 41))
    assert await prog.get("waits") == 3
    assert await prog.get("readback") == value and await prog.get("readback2") == value ^ 0xFFFF_FFFF
    assert [p[3] for p in t.packets].count("WAIT") == 3
    assert sigrok_swd(vcd) == expected_swd(t, ["LINERESET", "JTAG->SWD", "LINERESET"])


@cocotb.test()
async def test_swd_parity_error(dut):
    """The first DPIDR read comes back with a wrong parity bit: the driver reports it, the
    program reads DPIDR again; sigrok flags the same bit."""
    prog, t, vcd, addr, value = await run_swd(dut, 12, corrupt_parity=1,
                                              rng=random.Random(SEED * 43))
    assert await prog.get("parity_errors") == 1
    assert await prog.get("dpidr") == t.dpidr and await prog.get("readback") == value
    ann = sigrok_swd(vcd)
    # the first data word is followed by sigrok's parity-error note (computed, received)
    i = ann.index("0x%08x" % t.dpidr)
    assert ann[i + 1] in ("01", "10"), ann[i:i + 3]
    assert ann[:i + 1] + ann[i + 2:] == expected_swd(t, ["LINERESET", "JTAG->SWD", "LINERESET"])


@cocotb.test()
async def test_swd_needs_switch(dut):
    """Without the JTAG-to-SWD sequence the SWJ-DP stays in JTAG mode and never answers:
    the driver sees no ACK (all ones from the pull-up)."""
    prog, t, vcd, addr, value = await run_swd(dut, 12, skip_switch=1)
    assert s32(await prog.get("rc_dpidr")) == -3                 # SWD_ERR_NOACK
    assert not t.selected and t.packets == []
