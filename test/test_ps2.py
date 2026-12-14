"""PS/2 keyboard host in C on the full chip (sw/examples/ps2_keyboard.c, sw/lib/ps2.c), at
real PS/2 timing (the keyboard model clocks at 12.5 kHz, 16.7 kHz or 10 kHz; chip at 60 MHz).

CLK uio[0], DATA uio[1], both open-drain; the bench resolves each line as a wired-AND with a
pull-up (I2cBus) of the chip's pad and the keyboard model's pull-down (uio_in[6] / [7] as
model-only wires). Independent checks:
1. the program's results in DMEM (scan codes, answers to 0xED / 0xF2 / 0xEE / 0xFF, the
   parity error it saw and the 0xFE it sent, frame durations measured with WAIT time stamps);
2. the keyboard model (test/models/ps2_keyboard.py): what it received and ACKed, the host's
   request-to-send timing (CLK low >= 100 us before release with DATA low), every host DATA
   change inside a CLK-low phase with >= 5 us setup to the rising edge, the host never
   pulling CLK low while the device clocks, the stop bit; no pad ever drives a 1 (bus
   violations);
3. sigrok's ps2 decoder on the recorded lines (device-to-host only: sigrok cannot decode the
   host-to-device direction, so those frames are blanked out of its copy; see sigrok_copy()
   for a decoder bug worked around): every byte the keyboard sent, in order, and exactly one
   parity error per corrupted byte.
Run: make -C test TB=tb TESTS=test_ps2 WAVES=0 SIM_BUILD=sim_build/rtl_ps2 [COCOTB_TEST_FILTER=...]
"""
import os
import random
import re

import cocotb
from cocotb.triggers import ClockCycles

from system_util import setup, wait_status
from models.i2c_eeprom import I2cBus
from models.pins import Pin
from models.ps2_keyboard import Ps2Keyboard
from sigrok_decode import PinRecorder, decode, sigrok_available
from test_protocols import CLK_NS, PadRecorder, Program

ST_EBREAK = 2
F_CLK = 60e6
REAL_NS = 16.666667
CLK, DATA, CLK_DRV, DATA_DRV = 0, 1, 6, 7
SEED = int(os.environ.get("PROTO_SEED", "1"))

assert sigrok_available(("ps2",)), "sigrok-cli with the ps2 decoder is required"


def s32(v):
    return v - (1 << 32) if v & 0x8000_0000 else v


def sigrok_copy(rec, windows, pulses, path):
    """Copy of the recording for sigrok's ps2 decoder: CLK/DATA held high inside `windows`
    [(a, b)] (host-to-device frames, which the decoder does not support), plus a short CLK
    pulse (DATA high) at each cycle in `pulses`. The decoder (libsigrokdecode 0.5.3) emits a
    frame only at the falling edge AFTER its 11th bit and throws that edge away, so without
    the pulse it would eat the next frame's start bit."""
    out = PinRecorder(clock_period_ns=REAL_NS)
    pts = sorted({c for n in ("clk", "data") for c, _ in rec.changes(n)}
                 | {w for ab in windows for w in ab} | set(pulses) | {p + 30 for p in pulses})
    for c in pts:
        masked = any(a <= c < b for a, b in windows)
        v = {n: "1" if masked else rec.value(n, c) for n in ("clk", "data")}
        if any(p <= c < p + 30 for p in pulses):
            v = {"clk": "0", "data": "1"}
        out.record(c, v)
    out.write_vcd(path, end_cycle=pts[-1] + 1000)
    return path


async def run_ps2(dut, half_us, codes, bad_parity, leds):
    ld = await setup(dut, div=4)
    prog = Program(ld, "ps2_keyboard")
    await prog.load()
    await prog.set("n_codes", len(codes))
    await prog.set("leds", leds)
    bus = I2cBus(sda=(dut.uio_in, DATA), scl=(dut.uio_in, CLK))
    bus.add_scl(out=(dut.uio_out, CLK), oe=(dut.uio_oe, CLK), name="chip_clk")
    bus.add_sda(out=(dut.uio_out, DATA), oe=(dut.uio_oe, DATA), name="chip_data")
    bus.add_scl(drive_low=(dut.uio_in, CLK_DRV), name="kbd_clk")
    bus.add_sda(drive_low=(dut.uio_in, DATA_DRV), name="kbd_data")
    kbd = Ps2Keyboard((dut.uio_in, CLK), (dut.uio_in, DATA), (dut.uio_in, CLK_DRV),
                      (dut.uio_in, DATA_DRV), cycle_ns=CLK_NS, f_clk=F_CLK, half_us=half_us,
                      bad_parity=bad_parity)
    kbd.start()
    bus.start()
    rec = PadRecorder({"clk": Pin((dut.uio_in, CLK)), "data": Pin((dut.uio_in, DATA))})
    rec.rec = PinRecorder(clock_period_ns=REAL_NS)
    rec.start()
    await ld.run(1)
    await ClockCycles(dut.clk, 3000)
    kbd.send(codes)
    # frames ~ 22 * half_us us each; about 21 frames + answer delays + self test
    budget = int((21 * 22 * half_us + 12 * 700 + 2500) * 60)
    await ClockCycles(dut.clk, budget)
    s = await wait_status(ld, lambda s: s[0] == ST_EBREAK, timeout_frames=6000)
    await ClockCycles(dut.clk, 1000)
    vcd = rec.stop(f"ps2_{half_us}")
    assert s[0] == ST_EBREAK
    return prog, kbd, bus, rec, vcd


async def check(dut, half_us, codes, bad_parity, leds):
    prog, kbd, bus, rec, vcd = await run_ps2(dut, half_us, codes, bad_parity, leds)
    g = prog.get
    # 1. the program
    assert await g("done") == 0x600D
    assert [s32(await g("codes", i)) for i in range(len(codes))] == codes
    assert await g("parity_errors") == len(bad_parity)
    assert await g("resends") == len(bad_parity)
    ans = [s32(await g(n)) for n in ("ans_ed", "ans_leds")]
    ans += [s32(await g("ans_f2", i)) for i in range(3)]
    ans += [s32(await g("ans_ee"))] + [s32(await g("ans_ff", i)) for i in range(2)]
    assert ans == [0xFA, 0xFA, 0xFA, 0xAB, 0x83, 0xEE, 0xFA, 0xAA], [hex(a) for a in ans]
    period = 2 * kbd.half
    assert await g("frame_cycles") == 10 * period      # first to 11th falling edge
    assert await g("write_cycles") == 10 * period
    # 2. the keyboard model
    assert bus.violations == [], bus.violations[:3]
    assert kbd.errors == [], kbd.errors[:5]
    assert kbd.inhibited == []
    host = [b for _, _, b, ok, _ in kbd.received]
    assert all(ok for *_, ok, _ in kbd.received)
    assert host == [0xFE] * len(bad_parity) + [0xED, leds, 0xF2, 0xEE, 0xFF], host
    assert kbd.leds == leds
    # request to send: CLK held low 110 us, DATA low 10 us before release
    rts = [dur for t, dur in kbd.inhibits]
    assert len(rts) == len(host)
    assert all(abs(kbd.us(d) - 120) < 0.2 for d in rts), [kbd.us(d) for d in rts]
    dev = [b for _, _, b, _ in kbd.sent]
    exp_dev = []
    for i, c in enumerate(codes):
        exp_dev.append(c)
        if i in bad_parity:
            exp_dev.append(c)                            # resent after the host's 0xFE
    exp_dev += [0xFA, 0xFA, 0xFA, 0xAB, 0x83, 0xEE, 0xFA, 0xAA]
    assert dev == exp_dev, ([hex(b) for b in dev], [hex(b) for b in exp_dev])
    # host DATA changes: 5 us (300 cycles) after each falling edge, + the input synchronizer
    # and the output register (a few cycles, the same every time)
    assert kbd.host_delays and len(set(kbd.host_delays)) == 1, set(kbd.host_delays)
    assert 300 < kbd.host_delays[0] <= 305, kbd.host_delays[0]
    # 3. sigrok, device-to-host frames only
    windows = [(t_rel - 7200 - 2, t_end + 10) for _, t_end, _, _, t_rel in kbd.received]
    pulses = [t_end + 20 for _, t_end, _, _ in kbd.sent]
    assert not any(a <= p + 30 and p < b for p in pulses for a, b in windows)
    vcd = sigrok_copy(rec.rec, windows, pulses, vcd.replace(".vcd", "_d2h.vcd"))
    words = [a.text for a in decode(vcd, "ps2", {"clk": "clk", "data": "data"},
                                    annotation="word")]
    perr = decode(vcd, "ps2", {"clk": "clk", "data": "data"}, annotation="parity-err")
    vals = [int(re.search(r"([0-9A-Fa-f]{2})\s*$", w).group(1), 16) for w in words]
    dut._log.info("sigrok ps2 words %s, parity errors %d", words[:4], len(perr))
    assert vals == exp_dev, ([hex(v) for v in vals], [hex(b) for b in exp_dev])
    assert len(perr) == len(bad_parity)


@cocotb.test()
async def test_ps2_keyboard_12k5(dut):
    """12.5 kHz keyboard clock; one scan code arrives with a bad parity bit."""
    rng = random.Random(SEED * 41)
    codes = [0x1C, 0xF0, 0x1C, rng.choice([0x5A, 0x29, 0x76, 0x66])]
    await check(dut, 40, codes, bad_parity={1}, leds=0x05)


@cocotb.test()
@cocotb.parametrize(half_us=[30, 50])
async def test_ps2_keyboard_limits(dut, half_us):
    """The spec's clock limits: 16.7 kHz (30 us halves) and 10 kHz (50 us halves)."""
    rng = random.Random(SEED * 43 + half_us)
    codes = [rng.randrange(256) for _ in range(3)]
    await check(dut, half_us, codes, bad_parity={2}, leds=rng.randrange(8))
