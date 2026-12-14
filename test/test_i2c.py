"""I2C controller in C on the full chip (Plan 2, Task 6).

sw/examples/i2c_eeprom.c is loaded over the SPI loader and runs on thread 0. SCL = uio[1],
SDA = uio[0], both open-drain from timed ports. The bench resolves the bus as a wired-AND
(I2cBus: the chip's pads as value + output enable, the EEPROM model's pull-low, pull-ups) and
feeds the resolved levels back into the chip's uio_in[1:0]. uio_in[7] is only a bench wire
carrying the EEPROM model's "pull SDA low" (the program never reads that pin).

Checks, independent of each other:
- the program's own results in DMEM (return codes, read-back data, number of polls);
- the EEPROM model's memory and its view of the bus (writes, NACKed addresses);
- open-drain: no pad ever drives a 1 on SDA/SCL (I2cBus violations + direct check);
- sigrok's I2C decoder on a cycle-exact recording of the resolved bus: the decoded events
  (start, address, data, ack/nack, repeated start, stop) must match the expected list exactly;
- bus timing measured on the recording against the I2C spec (100 kHz / 400 kHz tables),
  plus the exact SCL period and SDA phase the driver promises.
Rise times: open-drain lines rise slowly (pull-up R x bus C). The EEPROM runs use a bus model
whose rising edges arrive `rise` cycles late (I2cBus rise_ns; rise = 1.2*RC to 70% of VDD for
the RC budget each preset is designed for), so the measured tVD;DAT, tHIGH, setup times etc.
include the rise, and the chip must still sample and read back correctly. preset_rules()
also checks the presets by arithmetic (the rules in the sw/lib/i2c.c header).
Run: make -C test TB=tb TESTS=test_i2c WAVES=0 SIM_BUILD=sim_build/rtl_i2c
"""
import math
import os
from collections import Counter

import cocotb
from cocotb.triggers import First
from cocotb.utils import get_sim_time

from system_util import CLK_NS, HERE, setup, wait_status
from test_system import build
from models.i2c_eeprom import I2cBus, I2cEeprom
from sigrok_decode import I2cEvent, PinRecorder, decode_i2c, sigrok_available

from metronome.elf import symbol  # noqa: E402
from metronome.iss import DMEM_BASE  # noqa: E402

SDA, SCL, DEV = 0, 1, 7        # uio bits: SDA, SCL, bench-only EEPROM pull-low wire
EEPROM, MISSING = 0x50, 0x51
PAGE = [0xA5, 0x5A, 0x00, 0xFF, 0x12, 0x34, 0x80, 0x01]   # written at word address 0x10
I2C_OK, I2C_NACK_ADDR, I2C_ERR_BUS = 0, -1, -3
F_CLK = 60e6                    # chip cycles -> seconds

# Driver timing per speed (sw/lib/i2c.c presets): period P, SCL low/high, sub-bit length Q,
# SDA delay, t_cond
TIMING = {
    0: dict(P=640, low=320, high=320, q=320, d=105, tc=372),   # 100 kHz (93.75 kHz)
    1: dict(P=164, low=82, high=82, q=82, d=28, tc=120),       # 400 kHz (366 kHz)
    2: dict(P=48, low=24, high=24, q=24, d=10, tc=32),         # simulation speed
}
# Rise-time budget each preset is designed for: bus RC time constant in seconds (the sim
# preset is not a real I2C speed: its budget is SIM_RISE cycles). An RC rise reaches 70% of
# VDD (logic 1 for the spec and the inputs) after 1.2*RC (1 - e^-1.2 = 0.70).
RC_BUDGET = {0: 1.0e-6, 1: 300e-9}
RISE_70 = 1.2
SIM_RISE = 4
SYNC = 3                        # a port sees a pin level ~3 cycles late (2-flop sync + output reg)


def rise_cycles(speed):
    """Modelled rise time (to 70%) in chip cycles for the speed's RC budget, rounded up."""
    if speed not in RC_BUDGET:
        return SIM_RISE
    return math.ceil(RISE_70 * RC_BUDGET[speed] * F_CLK - 1e-6)
# I2C spec minimums (UM10204 table 10), seconds; vd_max = max SCL-low -> data valid time
SPEC = {
    0: dict(f=100e3, low=4.7e-6, high=4.0e-6, hd_sta=4.0e-6, su_sta=4.7e-6, su_sto=4.0e-6,
            buf=4.7e-6, su_dat=250e-9, vd_max=3.45e-6),
    1: dict(f=400e3, low=1.3e-6, high=0.6e-6, hd_sta=0.6e-6, su_sta=0.6e-6, su_sto=0.6e-6,
            buf=1.3e-6, su_dat=100e-9, vd_max=0.9e-6),
}


def preset_rules(speed, rc=None):
    """The preset arithmetic of the sw/lib/i2c.c header, for a bus with time constant `rc`
    (default: the speed's budget). Each rule must hold for every RC from 0 to the budget;
    all are monotonic in RC, so checking rc=0 and rc=budget covers the range.
    Returns {rule: (value, limit, ok)} in cycles."""
    t, sp = TIMING[speed], SPEC[speed]
    rc = RC_BUDGET[speed] if rc is None else rc
    r = RISE_70 * rc * F_CLK                          # rise to 70%, cycles (not rounded)
    cyc = lambda sec: sec * F_CLK                     # noqa: E731
    P, L, H, Q, d, tc = t["P"], t["low"], t["high"], t["q"], t["d"], t["tc"]
    sample = d + P // 2 - SYNC                        # pin time of the SDA sample
    return {
        "1 tLOW": (L, cyc(sp["low"]), L >= cyc(sp["low"])),
        "2 tHIGH": (H - r, cyc(sp["high"]), H - r >= cyc(sp["high"])),
        "3 tVD;DAT = d + rise": (d + r, cyc(sp["vd_max"]), d + r <= cyc(sp["vd_max"])),
        "4 tSU;DAT": (L - d - r, cyc(sp["su_dat"]), L - d - r >= cyc(sp["su_dat"])),
        "5a sample after SCL high": (sample, L + r, sample >= L + r),
        "5b sample after target tVD": (sample, cyc(sp["vd_max"]), sample >= cyc(sp["vd_max"])),
        "5c sample before SCL falls": (sample, P - SYNC, sample < P - SYNC),
        "6 SCL read-back": (L + Q // 2 - SYNC, L + r, L + Q // 2 - SYNC >= L + r),
        "7 tHD;STA": (tc, cyc(sp["hd_sta"]), tc >= cyc(sp["hd_sta"])),
        "7 tSU;STA": (tc - r, cyc(sp["su_sta"]), tc - r >= cyc(sp["su_sta"])),
        "7 tSU;STO": (tc - r, cyc(sp["su_sto"]), tc - r >= cyc(sp["su_sto"])),
        "7 tBUF": (tc - r, cyc(sp["buf"]), tc - r >= cyc(sp["buf"])),
        "8 STOP read-back": (tc, r + SYNC, tc >= r + SYNC),
        "f <= max": (F_CLK / P, sp["f"], F_CLK / P <= sp["f"] * 1.0001),
    }


def check_preset_rules(speed, log=None):
    """Assert the rise-time rules at RC = 0 and at the RC budget."""
    for rc in (0.0, RC_BUDGET[speed]):
        for name, (v, lim, ok) in preset_rules(speed, rc).items():
            if log is not None:
                log.info("speed %d RC %4.0f ns: rule %-26s %9.1f vs %9.1f %s", speed,
                         rc * 1e9, name, v, lim, "ok" if ok else "FAIL")
            assert ok, (speed, rc, name, v, lim)
    # the explicit tVD;DAT budget: SDA change + modelled RC rise to 70% within the spec max
    t, sp = TIMING[speed], SPEC[speed]
    assert t["d"] / F_CLK + RISE_70 * RC_BUDGET[speed] <= sp["vd_max"]


def dmem(elf, name):
    return 0x40_0000 + symbol(elf, name) - DMEM_BASE


async def read_bytes(ld, a, n):
    """n bytes at any address, read as whole aligned words."""
    a0 = a & ~3
    raw = await ld.read(a0, (a + n - a0 + 3) & ~3)
    return raw[a - a0:a - a0 + n]


def s32(v):
    return v - (1 << 32) if v & 0x8000_0000 else v


class BusRecorder:
    """Records the resolved SCL/SDA (uio_in) and the chip's pads at every change, in clock
    cycles; checks open-drain on the pads directly."""

    def __init__(self, dut):
        self.dut = dut
        self.rec = PinRecorder(clock_period_ns=CLK_NS)
        self.edges = []          # (cycle, scl, sda, chip_scl_low, chip_sda_low)
        self.hard_ones = []
        self._task = None

    def _sample(self):
        d = self.dut
        c = int(get_sim_time("ns")) // CLK_NS
        vin, oe, out = (str(x.value).lower()[::-1] for x in (d.uio_in, d.uio_oe, d.uio_out))
        for b in (SDA, SCL):
            if oe[b] == "1" and out[b] != "0":
                self.hard_ones.append((c, b, out[b]))
        row = (c, int(vin[SCL]), int(vin[SDA]), int(oe[SCL] == "1"), int(oe[SDA] == "1"))
        if not self.edges or self.edges[-1][1:] != row[1:]:
            if self.edges and self.edges[-1][0] == c:
                self.edges[-1] = row
            else:
                self.edges.append(row)
            self.rec.record(c, {"scl": row[1], "sda": row[2]})

    async def _run(self):
        d = self.dut
        self._sample()
        while True:
            await First(d.uio_in.value_change, d.uio_oe.value_change, d.uio_out.value_change)
            self._sample()

    def start(self):
        self._task = cocotb.start_soon(self._run())
        return self

    def stop(self):
        self._task.cancel()


def expected_events(polls):
    """The bus traffic i2c_eeprom.c must produce, as sigrok names it."""
    ev = []

    def start(rep=False):
        ev.append(("repeat-start" if rep else "start", None))

    def addr(a, rd, ack=True):
        ev.append(("address-read" if rd else "address-write", a))
        ev.append(("ack" if ack else "nack", None))

    def wr(*bs):
        for b in bs:
            ev.extend([("data-write", b), ("ack", None)])

    def rd(*bs):
        for i, b in enumerate(bs):
            ev.extend([("data-read", b), ("ack" if i + 1 < len(bs) else "nack", None)])

    def stop():
        ev.append(("stop", None))

    start(); addr(MISSING, 0, ack=False); stop()                      # probe
    start(); addr(EEPROM, 0); wr(0x10, *PAGE); stop()                 # page write
    for _ in range(polls):                                            # ACK polling
        start(); addr(EEPROM, 0, ack=False); stop()
    start(); addr(EEPROM, 0); stop()
    start(); addr(EEPROM, 0); wr(0x13); start(True); addr(EEPROM, 1); rd(PAGE[3]); stop()
    start(); addr(EEPROM, 1); rd(*PAGE[4:8]); stop()                  # current address
    start(); addr(EEPROM, 0); wr(0x10); start(True); addr(EEPROM, 1); rd(*PAGE); stop()
    return ev


def measure(edges):
    """I2C timing on the resolved bus, in cycles. Returns lists per parameter."""
    m = {k: [] for k in ("low", "high", "rise_to_rise", "hd_sta", "su_sta", "su_sto", "buf",
                         "su_dat", "ctl_hd_dat", "ctl_vd_rise", "ctl_vd_fall", "dev_hd_dat",
                         "starts", "stops")}
    scl, sda = edges[0][1], edges[0][2]
    last_rise = last_fall = last_stop = start_at = sda_low_change = None
    high_had_cond = False
    prev_ctl = edges[0][4]
    # the chip's SDA pad changed since SCL fell / since the last SDA change: an SDA change now
    # is the chip's (with a slow rise the line follows the pad some cycles later)
    ctl_moved = False
    for c, s, d, _, ctl_sda in edges[1:]:
        if ctl_sda != prev_ctl:
            ctl_moved = True
        if s != scl:
            if s:   # rising
                if last_fall is not None:
                    m["low"].append(c - last_fall)
                if last_rise is not None and not high_had_cond:
                    m["rise_to_rise"].append(c - last_rise)
                if sda_low_change is not None:
                    m["su_dat"].append(c - sda_low_change)
                    sda_low_change = None
                last_rise, high_had_cond = c, False
            else:   # falling
                if start_at is not None:
                    m["hd_sta"].append(c - start_at)
                    start_at = None
                elif last_rise is not None:
                    m["high"].append(c - last_rise)
                last_fall = c
                ctl_moved = ctl_sda != prev_ctl
        if d != sda:
            if s and scl:                           # SDA moves while SCL is high
                high_had_cond = True
                if not d:                           # START / repeated START
                    m["starts"].append(c)
                    if last_stop is not None and last_stop > (last_rise or -1):
                        m["buf"].append(c - last_stop)
                    elif last_rise is not None:
                        m["su_sta"].append(c - last_rise)
                    start_at = c
                else:                               # STOP
                    m["stops"].append(c)
                    m["su_sto"].append(c - last_rise)
                    last_stop = c
            elif not s:                             # SDA moves while SCL is low
                sda_low_change = c
                if last_fall is not None:
                    if ctl_moved:
                        m["ctl_hd_dat"].append(c - last_fall)
                        m["ctl_vd_rise" if d else "ctl_vd_fall"].append(c - last_fall)
                    else:
                        m["dev_hd_dat"].append(c - last_fall)
            ctl_moved = False
        scl, sda, prev_ctl = s, d, ctl_sda
    return m


def check_timing(m, speed, log, rise=0):
    """`rise`: cycles each rising edge of the recorded bus lags the release (0 = ideal bus).
    Measured times start/end at the 70% point of a rise; for the spec, times that END at a
    rise (tLOW, tSU;DAT, tSU;STO: measured to the 30% point) are taken `rise` shorter."""
    t = TIMING[speed]
    us = lambda cyc: cyc / F_CLK * 1e6  # noqa: E731
    # the driver's own promises, exact to the cycle
    per = Counter(m["rise_to_rise"])
    assert per.most_common(1)[0][0] == t["P"], per
    assert min(m["rise_to_rise"]) == t["P"], per           # never faster than P
    assert set(m["high"]) == {t["high"] - rise}, Counter(m["high"])
    assert min(m["low"]) == t["low"] + rise, Counter(m["low"])
    assert Counter(m["ctl_vd_fall"]).most_common(1)[0][0] == t["d"], Counter(m["ctl_vd_fall"])
    vd = Counter(m["ctl_vd_rise"]).most_common(1)[0][0]    # tVD;DAT of a data bit, measured
    assert vd == t["d"] + rise, Counter(m["ctl_vd_rise"])
    assert min(m["ctl_hd_dat"]) >= t["d"]
    assert min(m["su_dat"]) >= t["low"] - t["d"]
    for k in ("hd_sta", "su_sto"):
        assert min(m[k]) >= t["tc"], (k, min(m[k]))
    for k in ("su_sta", "buf"):                            # start at a rise, end at a fall
        assert min(m[k]) >= t["tc"] - rise, (k, min(m[k]))
    log.info("speed %d (rise %d cycles): SCL period %d cycles = %.3f us (%.1f kHz); tLOW min "
             "%.3f us, tHIGH %.3f us; tVD;DAT %.3f us (SDA change %.3f us after SCL fall + "
             "rise), setup >= %.3f us; tHD;STA %.3f, tSU;STA %.3f, tSU;STO %.3f, tBUF %.3f us "
             "(min each)", speed, rise, t["P"], us(t["P"]), F_CLK / t["P"] / 1e3,
             us(min(m["low"]) - rise), us(min(m["high"])), us(vd), us(t["d"]),
             us(min(m["su_dat"]) - rise), us(min(m["hd_sta"])), us(min(m["su_sta"])),
             us(min(m["su_sto"]) - rise), us(min(m["buf"])))
    log.info("speed %d: SCL low times (cycles: count) %s; longest %.3f us (between bytes, "
             "while the CPU checks the last byte)", speed, dict(Counter(m["low"]).most_common(4)),
             us(max(m["low"])))
    if speed in SPEC:
        sp = SPEC[speed]
        sec = lambda cyc: cyc / F_CLK  # noqa: E731
        assert F_CLK / min(m["rise_to_rise"]) <= sp["f"] * 1.0001
        assert sec(min(m["low"]) - rise) >= sp["low"]
        assert sec(min(m["high"])) >= sp["high"]
        for k in ("hd_sta", "su_sta", "buf"):
            assert sec(min(m[k])) >= sp[k], (k, sec(min(m[k])))
        for k in ("su_sto", "su_dat"):
            assert sec(min(m[k]) - rise) >= sp[k], (k, sec(min(m[k]) - rise))
        assert sec(vd) <= sp["vd_max"], ("tVD;DAT", sec(vd))
        check_preset_rules(speed, log)


async def run_eeprom(dut, speed, write_ns, stretch_ns=0, rise=0):
    ld = await setup(dut)
    elf = build("i2c_eeprom")
    await ld.load_elf(elf)
    await ld.write_word(dmem(elf, "speed"), speed)

    bus = I2cBus(sda=(dut.uio_in, SDA), scl=(dut.uio_in, SCL), rise_ns=rise * CLK_NS)
    bus.add_sda(out=(dut.uio_out, SDA), oe=(dut.uio_oe, SDA), name="chip_sda")
    bus.add_scl(out=(dut.uio_out, SCL), oe=(dut.uio_oe, SCL), name="chip_scl")
    bus.add_sda(drive_low=(dut.uio_in, DEV), name="eeprom_sda")
    kw = {}
    if stretch_ns:
        bus.add_scl(drive_low=(dut.uio_in, 6), name="eeprom_scl")
        kw = dict(scl_drive=(dut.uio_in, 6), stretch_ns=stretch_ns)
    ee = I2cEeprom((dut.uio_in, SCL), (dut.uio_in, SDA), (dut.uio_in, DEV), addr=EEPROM,
                   write_ns=write_ns, **kw)
    bus.start()
    ee.start()
    rec = BusRecorder(dut).start()

    await ld.run(1)
    await wait_status(ld, lambda s: s[0] != 0, timeout_frames=100_000)
    rec._sample()
    rec.stop()
    bus.stop()
    ee.stop()
    res = {n: s32(await ld.read_word(dmem(elf, n))) for n in
           ("res_probe", "res_write", "res_poll", "res_random", "res_current", "res_seq",
            "polls", "ok", "done")}
    dut._log.info("program results: %s", res)
    data = b"".join([await read_bytes(ld, dmem(elf, n), k) for n, k in
                     (("random_byte", 1), ("current", 4), ("seq", 8))])
    assert res["done"] == 1
    assert not bus.violations and not rec.hard_ones, (bus.violations[:3], rec.hard_ones[:3])
    return res, data, ee, rec


async def eeprom_test(dut, speed, write_ns):
    rise = rise_cycles(speed)
    res, data, ee, rec = await run_eeprom(dut, speed, write_ns, rise=rise)
    # 1. the program's view
    assert res["res_probe"] == I2C_NACK_ADDR
    for k in ("res_write", "res_poll", "res_random", "res_current", "res_seq"):
        assert res[k] == I2C_OK, (k, res[k])
    assert res["polls"] >= 1, "write cycle should make at least one poll fail"
    assert list(data) == [PAGE[3]] + PAGE[4:8] + PAGE
    assert res["ok"] == 1
    # 2. the EEPROM model's view
    assert ee.mem[0x10:0x18] == bytes(PAGE)
    assert all(b == 0xFF for i, b in enumerate(ee.mem) if not 0x10 <= i < 0x18)
    assert ee.writes == [{0x10 + i: v for i, v in enumerate(PAGE)}]
    assert ee.nacked_addr == 1 + res["polls"]      # probe of 0x51 + busy polls
    # 3. sigrok, independent decoder
    if not sigrok_available(("i2c",)):
        raise AssertionError("sigrok-cli with the i2c decoder is required")
    vcd = os.path.join(HERE, "sim_build", f"i2c_speed{speed}.vcd")
    os.makedirs(os.path.dirname(vcd), exist_ok=True)
    rec.rec.write_vcd(vcd)
    got = [(e.kind, e.value) for e in decode_i2c(vcd, scl="scl", sda="sda")]
    exp = expected_events(res["polls"])
    assert got == exp, f"sigrok decoded {len(got)} events, expected {len(exp)}:\n" + "\n".join(
        f"{g} {e}" for g, e in zip(got, exp) if g != e)
    # 4. timing
    m = measure(rec.edges)
    assert len(m["starts"]) == sum(k in ("start", "repeat-start") for k, _ in exp)
    assert len(m["stops"]) == sum(k == "stop" for k, _ in exp)
    check_timing(m, speed, dut._log, rise=rise)


@cocotb.test()
async def test_i2c_fast_eeprom(dut):
    """Fast setting (48 cycles per SCL period), 4-cycle rises: everything, exact timing."""
    await eeprom_test(dut, 2, write_ns=25_000)


@cocotb.test()
async def test_i2c_eeprom_400k(dut):
    """400 kHz preset at 60 MHz on a bus with RC = 300 ns rises: everything, timing against
    the fast-mode spec, plus the rise-time arithmetic (check_preset_rules)."""
    await eeprom_test(dut, 1, write_ns=60_000)


@cocotb.test()
async def test_i2c_eeprom_100k(dut):
    """100 kHz preset at 60 MHz on a bus with RC = 1 us rises: everything, timing against
    the standard-mode spec, plus the rise-time arithmetic (check_preset_rules)."""
    await eeprom_test(dut, 0, write_ns=150_000)


@cocotb.test()
async def test_i2c_fast_stretch_detected(dut):
    """A slave that stretches SCL after its ACK: the ports cannot follow a stretched clock
    mid-byte, so the driver must notice (SCL read back wrong) and report I2C_ERR_BUS, and the
    bus must still end released (STOP) with no open-drain violation."""
    res, data, ee, rec = await run_eeprom(dut, 2, write_ns=0, stretch_ns=20_000)
    assert res["res_probe"] == I2C_NACK_ADDR
    assert res["res_write"] == I2C_ERR_BUS
    assert res["ok"] == 0
    last = rec.edges[-1]
    assert last[1] == 1 and last[2] == 1, last   # bus idle (both high) at the end
