"""Timed ports: RTL in lockstep with the ISS on instructions AND every pad, every cycle
(Plan 2, Task 3). The programs are those of model/tests/test_ports.py, plus a few more."""
import os
import sys

import cocotb

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "model"))
sys.path.insert(0, os.path.join(HERE, "..", "model", "tests"))
sys.path.insert(0, HERE)

from lockstep import run_lockstep  # noqa: E402
from metronome.enc import EBREAK, li, lw, addi, lui, sw  # noqa: E402
from metronome import ports as P  # noqa: E402
from test_ports import prog, cfg, setreg, BASE, R_PORT  # noqa: E402


def wrap(*items):
    return prog(li(R_PORT, BASE), *items, EBREAK)


PROGRAMS = {
    "out_at": (wrap(setreg(P.CFG, cfg(out=0)), setreg(P.OUT_VAL, 1), setreg(P.OUT_AT, 300),
                    setreg(P.OUT_VAL, 0), setreg(P.OUT_AT, 10)), None),
    "out_at_pending": (wrap(setreg(P.CFG, cfg(out=0)), setreg(P.OUT_VAL, 1), setreg(P.OUT_AT, 200),
                            setreg(P.OUT_VAL, 0), setreg(P.OUT_AT, 201)), None),
    "bits_msb": (wrap(setreg(P.PERIOD, 10), setreg(P.WIDTH, 8), setreg(P.CFG, cfg(out=0)),
                      setreg(P.START_AT, 400), setreg(P.TX, 0xA5)), None),
    "bits_lsb": (wrap(setreg(P.PERIOD, 7), setreg(P.WIDTH, 13), setreg(P.CFG, cfg(out=0, lsb=1)),
                      setreg(P.START_AT, 400), setreg(P.TX, 0x1A5B)), None),
    "back_to_back": (wrap(setreg(P.PERIOD, 4), setreg(P.WIDTH, 4),
                          setreg(P.CFG, cfg(out=0, lsb=1, idle=1)), setreg(P.START_AT, 300),
                          setreg(P.TX, 0x0), setreg(P.TX, 0xF), setreg(P.TX, 0x0)), None),
    "start_late": (wrap(setreg(P.PERIOD, 4), setreg(P.WIDTH, 2), setreg(P.CFG, cfg(out=0, idle=1)),
                        setreg(P.START_AT, 20), setreg(P.TX, 0)), None),
    "loopback": (wrap(setreg(P.PERIOD, 6), setreg(P.WIDTH, 12), setreg(P.CFG, cfg(out=2, inp=2)),
                      setreg(P.TX, 0xABC), setreg(P.TX, 0x123),
                      lw(5, R_PORT, P.RX), lw(6, R_PORT, P.RX)), None),
    "loopback_w32_msb": (wrap(setreg(P.PERIOD, 3), setreg(P.WIDTH, 32), setreg(P.CFG, cfg(out=4, inp=4)),
                              setreg(P.TX, 0xDEADBEEF), lw(5, R_PORT, P.RX)), None),
    "fifo_full": (wrap(setreg(P.PERIOD, 50), setreg(P.WIDTH, 8), setreg(P.CFG, cfg(out=0)),
                       [x for _ in range(6) for x in setreg(P.TX, 0x55)], lw(5, R_PORT, P.STATUS)),
                  None),
    "wait_rise": (wrap(setreg(P.CFG, cfg(inp=15)), setreg(P.WAIT, P.WAIT_RISE),
                       lw(5, R_PORT, P.EVENT_TIME)), {0: 0, 257: 1 << 15}),
    "wait_fall_uio": (wrap(setreg(P.CFG, cfg(inp=9)), setreg(P.WAIT, P.WAIT_FALL),
                           lw(5, R_PORT, P.EVENT_TIME)), {0: 1 << 9, 301: 0}),
    "wait_timeout": (wrap(setreg(P.PERIOD, 10), setreg(P.CFG, cfg(inp=15)),
                          setreg(P.WAIT, P.WAIT_RISE | (5 << 16)), lw(5, R_PORT, P.EVENT_TIME),
                          lw(6, R_PORT, P.STATUS)), None),
    "open_drain": (wrap(setreg(P.PERIOD, 4), setreg(P.WIDTH, 2),
                        setreg(P.CFG, cfg(out=8, od=1, idle=1, lsb=1)),
                        setreg(P.START_AT, 300), setreg(P.TX, 0b10)), None),
    "shared_pin": (wrap(setreg(P.CFG, cfg(out=3, idle=1), port=1),
                        setreg(P.CFG, cfg(out=3, idle=0))), None),
    "crc32_tx": (wrap(setreg(P.PERIOD, 2), setreg(P.WIDTH, 8), setreg(P.CFG, cfg(out=0, lsb=1)),
                      setreg(P.CRC_CFG, 31 | (1 << 5) | (1 << 7)), setreg(P.CRC_POLY, 0xEDB88320),
                      setreg(P.CRC_VALUE, 0xFFFFFFFF),
                      [x for b in (0x31, 0x32, 0x33, 0) for x in setreg(P.TX, b)],
                      lw(5, R_PORT, P.STATUS), lw(6, R_PORT, P.CRC_VALUE)), None),
    "crc_rx_loop": (wrap(setreg(P.PERIOD, 4), setreg(P.WIDTH, 16), setreg(P.CFG, cfg(out=1, inp=1)),
                         setreg(P.CRC_CFG, 15 | (2 << 7)), setreg(P.CRC_POLY, 0x1021),
                         setreg(P.TX, 0x1234), lw(5, R_PORT, P.RX), lw(6, R_PORT, P.CRC_VALUE)), None),
}
# edge capture (Plan 3 Task 2): CFG[30] SNIFF. The popped words ({level, NOW[30:0]}) are
# compared through the retired loads; STATUS shows the overflow flag and FIFO level.
_SN = 1 << 30
PROGRAMS.update({
    # port 1 (capture only) sniffs port 0's out pin; 2 pops, the rest overflows
    "sniff_loopback": (wrap(setreg(P.CFG, cfg(inp=0, en=0), port=1),
                            setreg(P.CFG, cfg(inp=0, en=0) | _SN, port=1),
                            setreg(P.PERIOD, 3), setreg(P.WIDTH, 16),
                            setreg(P.CFG, cfg(out=0, lsb=1, idle=1)), setreg(P.START_AT, 200),
                            setreg(P.TX, 0x5A3C), lw(5, R_PORT, P.RX + 0x100),
                            lw(6, R_PORT, P.RX + 0x100), lw(7, R_PORT, P.STATUS + 0x100)),
                       None),
    # an input pin with one-cycle pulses; another pin changing is not captured
    "sniff_input": (wrap(setreg(P.CFG, cfg(inp=9, out=1)),
                         setreg(P.CFG, cfg(inp=9, out=1) | _SN),
                         lw(5, R_PORT, P.RX), lw(6, R_PORT, P.RX), lw(7, R_PORT, P.RX),
                         lw(8, R_PORT, P.RX), lw(5, R_PORT, P.STATUS)),
                    {0: 0, 200: 1 << 9, 201: 0, 202: 1 << 9, 250: 3 << 9, 300: 0}),
    # a port sniffing its own out pin while it transmits: edges replace the shifted-in word
    "sniff_self": (wrap(setreg(P.PERIOD, 4), setreg(P.WIDTH, 8),
                        setreg(P.CFG, cfg(out=2, inp=2, lsb=1)),
                        setreg(P.CFG, cfg(out=2, inp=2, lsb=1) | _SN), setreg(P.TX, 0x96),
                        lw(5, R_PORT, P.RX), lw(6, R_PORT, P.RX), lw(7, R_PORT, P.STATUS),
                        setreg(P.STATUS, 0x200), lw(8, R_PORT, P.STATUS)), None),
})

for mode in range(4):
    PROGRAMS[f"spi_mode{mode}"] = (
        wrap(setreg(P.PERIOD, 8), setreg(P.WIDTH, 8),
             setreg(P.CFG, cfg(out=10, inp=10, clk=11, clk_en=1, cpol=mode >> 1, cpha=mode & 1)),
             setreg(P.TX, 0x96), setreg(P.TX, 0x3C), lw(5, R_PORT, P.RX), lw(6, R_PORT, P.RX)),
        None)
# Plan 3 Task 1: start on event, STATUS[10], OUT_AT at the wrap edge, GPIO set/clear aliases
from test_ports_plan3 import PLAN3_PROGRAMS  # noqa: E402
for _n, (_w, _inp) in PLAN3_PROGRAMS.items():
    PROGRAMS["plan3_" + _n] = (wrap(_w), _inp)
# Plan 3 Task 3: external clock (SPI target modes 0-3, RX overflow, CRC TX feed, I2C-like
# START / stretch / ACK / STOP, framing flags W1C, controller->target loopback on one chip)
from test_extclk import EXT_PROGRAMS  # noqa: E402
for _n, (_w, _inp) in EXT_PROGRAMS.items():
    PROGRAMS["ext_" + _n] = (wrap(_w), _inp)


@cocotb.test()
@cocotb.parametrize(name=sorted(PROGRAMS))
async def test_port_lockstep(dut, name):
    words, inputs = PROGRAMS[name]
    await run_lockstep(dut, words, max_cycles=1500, expect_halt=False, inputs=inputs)


# Random port programs (model/metronome/rgen_ports.py), every pad every cycle until all four
# threads have halted. Seeds from PORT_SEEDS ("3,17,40-45"); none by default. run-tests.sh
# passes the coverage-selected seeds of test/selected_port_seeds.txt (picked on the GPU by
# model/gpu_port_fuzz.py; its '#' line names the generator).
from metronome.rgen_ports import gen_port_program  # noqa: E402


def _parse_seeds(spec):
    seeds = []
    for part in spec.split(","):
        if "-" in part:
            a, b = part.split("-")
            seeds += range(int(a), int(b) + 1)
        elif part.strip():
            seeds.append(int(part))
    return seeds


PORT_SEEDS = _parse_seeds(os.environ.get("PORT_SEEDS", ""))


@cocotb.test(skip=not PORT_SEEDS)
@cocotb.parametrize(seed=PORT_SEEDS or [0])
async def test_port_random_lockstep(dut, seed):
    p = gen_port_program(seed)
    await run_lockstep(dut, p.imem, p.dmem, start_mask=p.mask, start_pc=p.start_pc,
                       inputs=p.inputs)
