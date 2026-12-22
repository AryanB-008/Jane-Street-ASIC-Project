"""CAN 2.0A/B node in C on the full chip (sw/examples/can_node.c, sw/lib/can.c).

TXD uio[7], RXD uio[6]; the program is loaded through the SPI port. The cases and their checks
are those of the ISS tests (test/can_cases.py, model/tests/test_can_iss.py). Three independent
views of every frame are compared:
1. the program's results in DMEM (frames received, results of can_send, error counters);
2. the bus model test/models/can_bus.py: reference nodes that send, receive, ACK, arbitrate and
   inject errors, and a monitor that checks every bit the chip drives (levels and edge times);
3. sigrok's can decoder on the recorded bus.
Run: make -C test TB=tb TESTS=test_can WAVES=0 SIM_BUILD=sim_build/rtl_can [COCOTB_TEST_FILTER=...]
"""
import math
import os
import random

import cocotb
from cocotb.triggers import ClockCycles, First, Timer
from cocotb.utils import get_sim_time

import can_cases as cc
from models.pins import Pin
from sigrok_decode import sigrok_available
from system_util import setup
from test_protocols import CLK_NS, DMEM_BASE, DMEM_SPI, Program, symbol

ST_RUN, ST_EBREAK = 0, 2
# one directory per simulator: both may run at the same time
VCD_DIR = os.path.join(cc.HERE, "sim_build", "can_vcd_" + cocotb.SIM_NAME.split()[0].lower())

assert sigrok_available(("can",)), "sigrok-cli with the can decoder is required"


class BusDriver:
    """Connects a CanBus to the pads. Time 0 of the bus is the cycle `start()` is called in.
    Everything happens 1 ns after a clock edge: the chip samples RXD at the next edge."""

    def __init__(self, dut, bus):
        self.dut, self.bus = dut, bus
        self.txd = Pin((dut.uio_out, cc.TXD))
        self.oe = Pin((dut.uio_oe, cc.TXD))
        self.t0 = 0
        self._last = None
        self._task = None

    def cycle(self):
        return int(get_sim_time("ns")) // CLK_NS - self.t0

    def _step(self):
        # an undriven TXD is pulled up (recessive) by the transceiver
        driven = self.oe.raw() == "1"
        level = self.txd.raw() if driven else "1"
        assert level in "01", f"TXD is {level}"
        rxd = self.bus.advance(self.cycle(), int(level))
        if rxd != self._last:
            self.dut.uio_in.value = rxd << cc.RXD
            self._last = rxd

    async def _run(self):
        edges = [self.dut.uio_out.value_change, self.dut.uio_oe.value_change]
        while True:
            self._step()
            due = (math.ceil(self.bus._wake) + self.t0) * CLK_NS + 1
            wait = max(due - int(get_sim_time("ns")), 1)
            await First(Timer(wait, "ns"), *edges)
            if int(get_sim_time("ns")) % CLK_NS == 0:
                await Timer(1, "ns")

    def start(self):
        self.t0 = int(get_sim_time("ns")) // CLK_NS
        self._task = cocotb.start_soon(self._run())

    def stop(self):
        self._task.cancel()


async def run_rtl(dut, case, tail=30):
    ld = await setup(dut, div=4)
    dut.uio_in.value = 1 << cc.RXD
    prog = Program(ld, "can_node")
    await prog.load()
    for name, off, data in case.writes():
        await ld.write(prog.addr(name) + off, data)
    drv = BusDriver(dut, case.bus)
    await ld.run(1)
    drv.start()
    while (await ld.status())[0] == ST_RUN:
        assert drv.cycle() < case.max_cycles, (
            f"not done after {drv.cycle()} cycles; violations {case.bus.monitor.violations[:4]}")
        await ClockCycles(dut.clk, 20 * case.P)
    await ClockCycles(dut.clk, tail * case.P)
    s = await ld.status()
    cycles = drv.cycle()
    drv.stop()
    assert s[0] == ST_EBREAK and s[1] == s[2] == ST_RUN, s
    await ld.halt()
    # all variables of the program; the rest of DMEM is never written (unknown after power-up)
    dmem = await ld.read(DMEM_SPI, symbol(prog.elf, "__data_end") - DMEM_BASE)
    run = cc.Run(case, prog.elf, dmem, cycles)
    m = run.mon
    dut._log.info("CAN %s %s: %d frames, ACK offsets %s, flag offsets %s, join offsets %s",
                  case.name, cc.RATE.get(case.P, case.P), len(m.frames), sorted(set(m.ack_starts)),
                  sorted(set(round(x) for x in m.flag_starts)), sorted(set(m.joins)))
    return run


@cocotb.test()
@cocotb.parametrize(P=[480, 240, 120])
async def test_can_types(dut, P):
    """All 24 frame formats and lengths, spread over the three rates (every type at every rate
    and in both directions: the ISS tests)."""
    f = cc.all_types()
    tx, rx = {480: (f[3::8], f[7::8]), 240: (f[1::4], f[1::4]), 120: (f[::2], f[::2])}[P]
    n = cc.check_exchange(await run_rtl(dut, cc.case_send(P, tx, "rtl_send")), VCD_DIR)
    dut._log.info("sigrok agrees on %d frames sent", n)
    n = cc.check_exchange(await run_rtl(dut, cc.case_receive(P, rx, "rtl_recv")), VCD_DIR)
    dut._log.info("sigrok agrees on %d frames received", n)


@cocotb.test()
async def test_can_stuffing(dut):
    """Longest runs and most stuff bits, 500 kbit/s, both ways."""
    f = cc.stuffing()
    cc.check_exchange(await run_rtl(dut, cc.case_send(120, f, "rtl_stuff_tx")), VCD_DIR)
    cc.check_exchange(await run_rtl(dut, cc.case_receive(120, f, "rtl_stuff_rx")), VCD_DIR)


@cocotb.test()
@cocotb.parametrize(seed=[1, 2])
async def test_can_mixed(dut, seed):
    """Random frames both ways, the chip and two other nodes send whenever they like, 500 kbit/s;
    seed 2 with a fourth thread busy all the time."""
    run = await run_rtl(dut, cc.case_mixed(120, 40 + seed, n_chip=6, n_node=4, busy=seed - 1))
    n = cc.check_exchange(run, VCD_DIR)
    assert seed == 1 or run.word("work") > 1000
    dut._log.info("sigrok agrees on %d frames", n)


@cocotb.test()
async def test_can_arbitration(dut):
    """Won and lost against neighbouring identifiers, 500 kbit/s."""
    pairs = cc.neighbours(random.Random(120))[::4][:6]
    cc.check_arbitration(await run_rtl(dut, cc.case_arbitration(120, pairs, "rtl_arb")), pairs,
                         VCD_DIR)


@cocotb.test()
@cocotb.parametrize(kind=["crc", "stuff", "crcdel", "ackdel", "eof"])
async def test_can_receive_errors(dut, kind):
    """Damaged frames: error flag at the right bit, frame dropped, the repeated one taken."""
    cc.check_corrupt(await run_rtl(dut, cc.case_corrupt(120, kind)), kind, VCD_DIR)


@cocotb.test()
async def test_can_transmit_errors(dut):
    """Nobody acknowledges; a node destroys our bits in every field."""
    cc.check_no_ack(await run_rtl(dut, cc.case_no_ack(120)))
    cc.check_bit_error(await run_rtl(dut, cc.case_bit_error(120)), VCD_DIR)


@cocotb.test()
@cocotb.parametrize(ppm=[10000, -10000])
async def test_can_clock_offset(dut, ppm):
    """The other node's bit time off by the supported 1 %, longest frames both ways."""
    cc.check_exchange(await run_rtl(dut, cc.case_offset(120, ppm, "rtl_offset")), VCD_DIR)
