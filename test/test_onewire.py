"""1-Wire bus master in C on the full chip, talking to a DS18B20-style device model.

sw/examples/onewire_ds18b20.c is loaded over the SPI loader and runs on thread 0; the bus is
uio[5], open-drain from timed port 0. OneWireBench resolves the wired-AND (chip pad, device
model, pull-up) and feeds the line back into uio_in[5]. Checks, independent of each other:
- the program's results in DMEM: ROM code, scratchpad (temperature written by CONVERT T,
  TH/TL/config from WRITE SCRATCHPAD), CRC8 in software and on port 1's CRC unit, a wrong
  MATCH ROM code reads 0xFF.. (CRC error), the presence pulse the port's watcher measured;
- the device model's view: command log, and its timing checks (slot >= 60 us, recovery >=
  1 us, tRSTH >= 480 us, write data stable over the whole 15..60 us sampling window, the
  master samples read data inside the 15 us the device holds it);
- the chip's own pulses on the pad, exact to the cycle and against the Maxim spec (reset low
  500 us, tLOW1 5 us, tLOW0 65 us, slot 70 us, reset release -> first slot >= 480 us);
- open-drain: the pad never drives a 1;
- sigrok's onewire_link (bits, reset, presence, no warnings) and onewire_network (ROM
  commands, ROM codes, data bytes) decoders on a real-time recording of the line.
Run: make -C test TB=tb TESTS=test_onewire WAVES=0 SIM_BUILD=sim_build/rtl_onewire
"""
import os
from collections import Counter

import cocotb

from system_util import CLK_NS, HERE, setup, wait_status
from test_system import build
from models.onewire import Ds18b20, OneWireBench, crc8, make_rom
from realtime_vcd import sigrok, write_vcd

from metronome.elf import symbol  # noqa: E402
from metronome.iss import DMEM_BASE  # noqa: E402

BIT = 5                       # uio[5]
F = 60.0                      # cycles per us
Q = 300                       # sub-bit, cycles
TH, TL, CFG = 0x4B, 0x46, 0x7F
OW_NO_DEVICE, OW_ERR_CRC = -1, -4


def dmem(elf, name):
    return 0x40_0000 + symbol(elf, name) - DMEM_BASE


def s32(v):
    return v - (1 << 32) if v & 0x8000_0000 else v


async def read_bytes(ld, a, n):
    a0 = a & ~3
    raw = await ld.read(a0, (a + n - a0 + 3) & ~3)
    return raw[a - a0:a - a0 + n]


async def run_prog(dut, dev):
    ld = await setup(dut)
    elf = build("onewire_ds18b20")
    await ld.load_elf(elf)
    bench = OneWireBench(dut, BIT, dev, CLK_NS).start()
    await ld.run(1)
    await wait_status(ld, lambda s: s[0] != 0, timeout_frames=1_000_000)
    bench._update()
    bench.stop()
    names = ("res_rom", "res_write", "res_convert", "res_scratch", "res_wrong", "polls",
             "pd_fall", "pd_rise", "release", "crc_rom_sw", "crc_rom_hw", "crc_sp_sw",
             "crc_sp_hw", "done")
    res = {n: s32(await ld.read_word(dmem(elf, n))) for n in names}
    for n, k in (("rom", 8), ("scratch", 9), ("wrong", 9)):
        res[n] = await read_bytes(ld, dmem(elf, n), k)
    dut._log.info("program results: %s", res)
    assert res["done"] == 1
    assert not bench.hard_ones, bench.hard_ones[:3]
    return res, bench


def byte_bits(*bs):
    return [(b >> i) & 1 for b in bs for i in range(8)]


def expected_segments(rom, sp, polls):
    """sp: the 9 scratchpad bytes (with CRC). Line bits per reset, as the program and the device put them on the bus."""
    wrong = bytearray(rom)
    wrong[1] ^= 0x10
    return [
        byte_bits(0x33, *rom),
        byte_bits(0x55, *rom, 0x4E, TH, TL, CFG),
        byte_bits(0xCC, 0x44) + [0] * polls + [1],
        byte_bits(0x55, *rom, 0xBE, *sp),
        byte_bits(0x55, *wrong, 0xBE) + [1] * 72,
    ]


def expected_network(segs):
    """What onewire_network says for those bits (8-bit command, 64-bit ROM for READ/MATCH
    ROM, then whole data bytes)."""
    names = {0x33: "Read ROM", 0x55: "Match ROM", 0xCC: "Skip ROM"}
    out = []
    for bits in segs:
        out.append("Reset/presence: true")
        val = lambda bb: sum(b << i for i, b in enumerate(bb))  # noqa: E731
        cmd = val(bits[:8])
        out.append(f"ROM command: 0x{cmd:02x} '{names[cmd]}'")
        rest = bits[8:]
        if cmd in (0x33, 0x55):
            out.append(f"ROM: 0x{val(rest[:64]):016x}")
            rest = rest[64:]
        out += [f"Data: 0x{val(rest[i:i + 8]):02x}" for i in range(0, len(rest) - 7, 8)]
    return out


def pad_pulses(edges):
    """Chip pull-low intervals [(fall, rise)] in cycles, and resolved-line rises."""
    pulses, start = [], None
    for c, line, chip, dev in edges:
        if chip and start is None:
            start = c
        elif not chip and start is not None:
            pulses.append((start, c))
            start = None
    return pulses


def check_pad_timing(pulses, n_bytes, log):
    """Exact cycles and the Maxim spec (standard speed) for every pulse the chip makes."""
    us = lambda c: c / F  # noqa: E731
    resets, slots = [], []
    for i, (a, b) in enumerate(pulses):
        low = b - a
        if us(low) >= 480:
            assert low == 30000 and us(low) <= 960, low          # tRSTL 480..960
            resets.append(i)
        else:
            assert low in (Q, 13 * Q), low                         # tLOW1 / tLOW0, exact
            assert 1 <= us(low) < 15 or 60 <= us(low) < 120
            slots.append(i)
    for i in range(1, len(pulses)):
        prev, cur = pulses[i - 1], pulses[i]
        if i - 1 in resets:
            assert us(cur[0] - prev[1]) >= 480, us(cur[0] - prev[1])   # tRSTH
        else:
            assert us(cur[0] - prev[0]) >= 60 + 1                   # tSLOT + tREC
            assert us(cur[0] - prev[1]) >= 1                        # tREC
    # slot to slot: 70 us exactly inside one ow_slots() call (a byte: 7 gaps), a little
    # longer between calls (the CPU checks the byte, then queues the next one)
    gaps = [pulses[i][0] - pulses[i - 1][0] for i in slots[1:] if i - 1 in slots]
    assert min(gaps) == 14 * Q
    assert Counter(gaps)[14 * Q] >= 7 * n_bytes, (Counter(gaps).most_common(3), n_bytes)
    log.info("1-Wire pad: %d resets (low %.1f us), %d slots: tLOW1 %.1f us, tLOW0 %.1f us, "
             "slot %.1f us (%d of %d slot-to-slot gaps exact; between calls up to %.1f us)",
             len(resets), us(30000), len(slots), us(Q), us(13 * Q), us(14 * Q),
             Counter(gaps)[14 * Q], len(gaps), us(max(gaps)))
    return resets, slots


@cocotb.test()
async def test_onewire_ds18b20(dut):
    rom = make_rom(serial=0x0000_5EED_1A2B)
    # rdv 16 us: a 0 bit the device sends is a 16 us low pulse (sigrok's link decoder calls
    # a pulse < 15 us a 1, so exactly 15 us would be a tie on its 10 ns grid). The ISS tests
    # run the device with the 15 us minimum.
    dev = Ds18b20(rom=rom, pdh_us=30, pdl_us=120, rdv_us=16, conv_us=1500,
                  temp_c16=0x0191)                               # +25.0625 C
    res, bench = await run_prog(dut, dev)
    sp = bytes([0x91, 0x01, TH, TL, CFG, 0xFF, 0x0C, 0x10])
    # 1. program
    for k in ("res_rom", "res_write", "res_convert", "res_scratch"):
        assert res[k] == 0, (k, res[k])
    assert res["res_wrong"] == OW_ERR_CRC
    assert res["rom"] == rom
    assert res["scratch"] == sp + bytes([crc8(sp)])
    assert res["wrong"] == b"\xff" * 9
    assert res["crc_rom_sw"] == res["crc_rom_hw"] == rom[7]
    assert res["crc_sp_sw"] == res["crc_sp_hw"] == crc8(sp)
    assert res["polls"] >= 1500 // 70 - 1
    lat = res["pd_fall"] - res["release"] - dev.cyc(30)
    assert res["pd_rise"] - res["pd_fall"] == dev.cyc(120)        # exact presence width
    assert 1 <= lat <= 4, lat                                    # pad + input synchronizer
    dut._log.info("presence seen by the port: %.3f us after release (+%d cycles of pad and "
                  "synchronizer delay), %.3f us long", (res["pd_fall"] - res["release"]) / F,
                  lat, (res["pd_rise"] - res["pd_fall"]) / F)
    # 2. device model
    assert not dev.errors, dev.errors[:5]
    log = [e for e in dev.log if e[0] != "convert_done"]
    assert log == [("reset", True), ("rom", 0x33),
                   ("reset", True), ("rom", 0x55), ("match", True), ("func", 0x4E),
                   ("write_sp", (TH, TL, CFG)),
                   ("reset", True), ("rom", 0xCC), ("func", 0x44),
                   ("reset", True), ("rom", 0x55), ("match", True), ("func", 0xBE),
                   ("reset", True), ("rom", 0x55), ("match", False)]
    # 3. pad timing
    pulses = pad_pulses(bench.edges)
    segs = expected_segments(rom, sp + bytes([crc8(sp)]), res["polls"])
    n_bytes = (sum(len(s) for s in segs) - res["polls"] - 1) // 8
    resets, slots = check_pad_timing(pulses, n_bytes, dut._log)
    assert len(resets) == 5 and len(slots) == sum(len(s) for s in segs)
    # 4. sigrok
    vcd = os.path.join(HERE, "sim_build", "onewire.vcd")
    os.makedirs(os.path.dirname(vcd), exist_ok=True)
    changes = [(c, line) for c, line, _, _ in bench.edges]
    # end 1 ms after the last edge: the link decoder emits a bit only once its slot's 60 us
    # are over, and needs the recording to go on that long
    write_vcd(vcd, changes, "ow", changes[-1][0] + 60000)
    link = [t for _, t in sigrok(vcd, "onewire_link:owr=ow", "onewire_link=reset:presence:bit")]
    exp_link = []
    for bits in segs:
        exp_link += ["Reset", "Presence: true"] + [f"Bit: {b}" for b in bits]
    assert link == exp_link, [(i, a, b) for i, (a, b) in enumerate(zip(link, exp_link))
                              if a != b][:5] or (len(link), len(exp_link))
    warn = sigrok(vcd, "onewire_link:owr=ow", "onewire_link=warnings")
    assert not warn, warn[:5]
    net = [t for _, t in sigrok(vcd, "onewire_link:owr=ow,onewire_network",
                                "onewire_network=text")]
    assert net == expected_network(segs), net


@cocotb.test()
async def test_onewire_no_device(dut):
    """No device on the bus: every reset finds no presence pulse."""
    dev = Ds18b20(present=False)
    res, bench = await run_prog(dut, dev)
    for k in ("res_rom", "res_write", "res_convert", "res_scratch", "res_wrong"):
        assert res[k] == OW_NO_DEVICE, (k, res[k])
    pulses = pad_pulses(bench.edges)
    assert [b - a for a, b in pulses] == [30000] * 5
