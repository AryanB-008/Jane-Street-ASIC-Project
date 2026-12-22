"""USB low-speed keyboard in C on the full chip (sw/examples/usb_keyboard.c, sw/lib/usb_ls.c),
plugged into a USB host at the real bit rate (40 clocks of 60 MHz per bit).

D+ uio[0], D- uio[1]. Independent checks:
1. the host model (test/models/usb_host.py, written from the USB specification) enumerates the
   device as a PC does and reads its keys; it checks every edge of the device against the bit
   grid, sync, stuffing, CRC-16, data toggles, the end of packet, the turnaround (2 to 7.5 bit
   times) and that the two ends never drive the bus together;
2. sigrok's usb_signalling and usb_packet decoders on the recorded lines: the same packets, in
   the same order, with every CRC right;
3. the program's variables in DMEM, read over the SPI port at the end.
Run: make -C test TB=tb TESTS=test_usb WAVES=0 SIM_BUILD=sim_build/rtl_usb [COCOTB_TEST_FILTER=...]
"""
import os
import random

import cocotb
from cocotb.triggers import FallingEdge

from models.usb_host import (ACK, DATA0, DATA1, IN, NAK, OUT, SETUP, STALL, UsbHost, control_in,
                             control_out, enumerate_device, tx_in)
from sigrok_decode import PinRecorder, decode, sigrok_available
from system_util import setup
from test_protocols import Program

KEYS = {0x2C: " ", 0x28: "\n", **{4 + i: chr(97 + i) for i in range(26)}}
DEVICE = bytes.fromhex("120110010000000809120100000101020001")
SEED = int(os.environ.get("PROTO_SEED", "1"))
NAMES = {OUT: "OUT", IN: "IN", SETUP: "SETUP", DATA0: "DATA0", DATA1: "DATA1", ACK: "ACK",
         NAK: "NAK", STALL: "STALL"}

assert sigrok_available(("usb_signalling", "usb_packet")), "sigrok-cli with USB is required"


def read_keys(addr, n):
    out, pid = "", DATA0
    for _ in range(n):
        for down in (1, 0):
            r = yield from tx_in(addr, 1, pid)
            pid ^= DATA0 ^ DATA1
            assert len(r) == 8 and bool(r[2]) == bool(down)
            if down:
                out += KEYS[r[2]]
    return out


async def plug_in(dut, script, text, **host):
    ld = await setup(dut, div=4)
    dut.uio_in.value = 2                        # J: D- high
    prog = Program(ld, "usb_keyboard")
    await prog.load()
    await prog.set_bytes("text", (text + "\0").ljust(8, "\0").encode())
    h = UsbHost(**host)
    rec = PinRecorder(clock_period_ns="16.666667")
    await ld.run(1)

    def whole():
        yield ("idle", 1000)
        return (yield from script)
    h.start(whole())
    last = None
    while not h.done:
        await FallingEdge(dut.clk)
        out, oe = int(dut.uio_out.value), int(dut.uio_oe.value) & 3
        bus = h.tick(out & 1, out >> 1 & 1, oe)
        if bus != last:
            dut.uio_in.value = bus[0] | bus[1] << 1
            rec.record(h.t, {"dp": bus[0], "dm": bus[1]})
            last = bus
        assert h.t < 1_500_000, "host script did not finish"
    rec.record(h.t + 400, {"dp": 0, "dm": 1})
    assert not h.errors, h.errors[:5]
    assert 2.0 <= min(h.replies) and max(h.replies) <= 7.5, (min(h.replies), max(h.replies))
    dut._log.info(f"{len(h.log)} packets, {len(h.replies)} answers in {min(h.replies):.2f} to "
                  f"{max(h.replies):.2f} bit times, {h.t} clocks")
    check_sigrok(dut, h, rec)
    await ld.halt()                             # memory can be read only while no thread runs
    return prog, h


def check_sigrok(dut, h, rec):
    vcd = f"usb_{os.getpid()}.vcd"
    rec.write_vcd(vcd)

    def ann(name):
        return decode(vcd, "usb_signalling", {"dp": "dp", "dm": "dm"}, {"signalling": "low-speed"},
                      annotation=name, stack="usb_packet:signalling=low-speed")
    seen = []
    for pid, name in NAMES.items():
        seen += [(a.start, pid) for a in ann(f"packet-{name.lower()}")]
    seen.sort()
    want = [p[0] for _, who, p in sorted(h.log, key=lambda x: x[0]) if p]
    assert [p for _, p in seen] == want, (len(seen), len(want))
    for bad in ("sync-err", "crc5-err", "crc16-err"):
        assert not ann(bad), bad
    n_data = sum(p in (DATA0, DATA1) for p in want)
    assert len(ann("crc16-ok")) == n_data
    dut._log.info(f"sigrok: the same {len(want)} packets, {n_data} data CRCs right")
    os.remove(vcd)


async def expect_vars(prog, **want):
    got = {v: await prog.get(v) for v in want}
    assert got == want


@cocotb.test()
async def test_usb_descriptors(dut):
    """First half of what a PC asks a new keyboard, at the smallest legal packet spacing."""
    prog, h = await plug_in(dut, enumerate_device(part=1), "a", gap=2.0)
    r = h.result
    assert r["device"] == DEVICE and r["dev8"] == DEVICE[:8] and r["set_address"] == "ack"
    assert len(r["config"]) == 34 and r["cfg9"] == r["config"][:9]
    assert r["langs"] == b"\x04\x03\x09\x04"
    assert r["maker"][2:].decode("utf-16le") == "Metronome"
    await expect_vars(prog, usb_address=5, usb_configured=0, usb_resets=1, usb_errors=0)


@cocotb.test()
async def test_usb_configuration(dut):
    """The second half: names, a request to refuse, configuration, HID report, LEDs."""
    prog, h = await plug_in(dut, enumerate_device(part=2), "a", gap=2.0)
    r = h.result
    assert r["product"][2:].decode("utf-16le") == "Keyboard"
    assert r["qualifier"] == "stall" and len(r["report"]) == 63
    assert r["set_config"] == r["set_idle"] == r["leds"] == "ack"
    await expect_vars(prog, usb_address=5, usb_configured=1, usb_resets=1, usb_errors=0,
                      usb_out_byte=2)


@cocotb.test()
async def test_usb_typing(dut):
    """Plug in and type, with the host's clock 0.25% off and every edge up to 25 ns off."""
    rng = random.Random(SEED)

    def script():
        yield ("reset", 20)
        yield ("idle", 200)
        assert (yield from control_out(0, 0x00, 5, 77, 0)) == "ack"
        yield ("idle", 300)
        assert (yield from control_in(77, 0x80, 6, 0x0100, 0, 18)) == DEVICE
        assert (yield from control_out(77, 0x00, 9, 1, 0)) == "ack"
        return (yield from read_keys(77, 3))
    prog, h = await plug_in(dut, script(), "hi\n", clock=rng.choice([0.9975, 1.0025]),
                            gap=rng.uniform(2.0, 5.0), phase=rng.random(),
                            jitter=lambda: rng.uniform(-1.5, 1.5))
    assert h.result == "hi\n"
    await expect_vars(prog, usb_address=77, usb_configured=1, usb_resets=1, usb_errors=0)
