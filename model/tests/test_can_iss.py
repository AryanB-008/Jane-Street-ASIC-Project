"""CAN driver (sw/lib/can.c, example sw/examples/can_node.c) on the ISS, against the bus model
test/models/can_bus.py and sigrok. The cases are in test/can_cases.py; test/test_can.py runs
them on the RTL."""
import os
import random
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "test"))

import can_cases as cc  # noqa: E402
from models.can_bus import Frame  # noqa: E402
from test_protocols_iss import Prog  # noqa: E402
from metronome.iss import HALT_EBREAK, RUNNING  # noqa: E402

VCD_DIR = os.path.join(HERE, "..", "..", "test", "sim_build", "can_iss_vcd")
GPIO = 7                                # GPIO bit of uio[0]


def run_iss(case, tail=30):
    """Run a case. The pads follow the RTL's delays: outputs are registered (pad_out_*), inputs
    pass the two-flop synchronizer (level of cycle c is seen in cycle c + 2)."""
    p = Prog("can_node")
    for name, off, data in case.writes():
        _poke(p, name, off, data)
    m, bus = p.m, case.bus
    tx, oe, rx = GPIO + cc.TXD, cc.TXD, GPIO + cc.RXD
    m.gpio_in = 1 << rx
    m.enable(1)
    d1 = d2 = 1
    stop = None
    advance, step = bus.advance, m.step
    for c in range(case.max_cycles):
        m.gpio_in = d2 << rx
        step()
        txd = (m.pad_out_val >> tx) & 1 if (m.pad_out_oe >> oe) & 1 else 1
        d2, d1 = d1, advance(c, txd)
        if stop is None:
            if m.status[0] != RUNNING:
                stop = c + tail * case.P
        elif c >= stop:
            break
    assert m.status[0] == HALT_EBREAK, f"not done after {c} cycles: {m.status}"
    assert m.status[1] == m.status[2] == RUNNING
    dmem = b"".join(w.to_bytes(4, "little") for w in m.dmem)
    run = cc.Run(case, p.elf, dmem, c)
    run.machine = m
    return run


def _poke(p, name, off, data):
    a = p.addr(name) + off
    for i, b in enumerate(data):
        w, sh = (a + i) // 4, 8 * ((a + i) % 4)
        p.m.dmem[w] = (p.m.dmem[w] & ~(0xFF << sh)) | (b << sh)


RATES = [480, 240, 120]


@pytest.mark.parametrize("P", RATES)
@pytest.mark.parametrize("part", [0, 1])
def test_can_send_all_types(P, part):
    frames = cc.all_types()[part * 12:part * 12 + 12]
    cc.check_exchange(run_iss(cc.case_send(P, frames, f"send{part}")), VCD_DIR)


@pytest.mark.parametrize("P", RATES)
@pytest.mark.parametrize("part", [0, 1])
def test_can_receive_all_types(P, part):
    frames = cc.all_types()[part * 12:part * 12 + 12]
    cc.check_exchange(run_iss(cc.case_receive(P, frames, f"recv{part}")), VCD_DIR)


@pytest.mark.parametrize("P", RATES)
def test_can_stuffing(P):
    cc.check_exchange(run_iss(cc.case_send(P, cc.stuffing(), "stuff_tx")), VCD_DIR)
    cc.check_exchange(run_iss(cc.case_receive(P, cc.stuffing(), "stuff_rx")), VCD_DIR)


@pytest.mark.parametrize("P", RATES)
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_can_mixed(P, seed):
    """Random frames from the chip and two nodes with clocks 0.3 % off either way."""
    cc.check_exchange(run_iss(cc.case_mixed(P, seed, offsets=(0.003, -0.003))), VCD_DIR)


@pytest.mark.parametrize("P", RATES)
@pytest.mark.parametrize("part", range(4))
def test_can_arbitration(P, part):
    pairs = cc.neighbours(random.Random(P))[part::4]
    cc.check_arbitration(run_iss(cc.case_arbitration(P, pairs, f"arb{part}")), pairs, VCD_DIR)


@pytest.mark.parametrize("P", RATES)
def test_can_no_ack(P):
    cc.check_no_ack(run_iss(cc.case_no_ack(P)))


@pytest.mark.parametrize("P", RATES)
def test_can_late_ack_error_passive(P):
    cc.check_late_ack(run_iss(cc.case_late_ack(P)), VCD_DIR)


@pytest.mark.parametrize("P", RATES)
@pytest.mark.parametrize("ext", [False, True])
@pytest.mark.parametrize("kind", cc.KINDS)
def test_can_receive_errors(P, kind, ext):
    cc.check_corrupt(run_iss(cc.case_corrupt(P, kind, ext)), kind, VCD_DIR)


@pytest.mark.parametrize("P", RATES)
@pytest.mark.parametrize("ext", [False, True])
def test_can_bit_errors(P, ext):
    cc.check_bit_error(run_iss(cc.case_bit_error(P, ext)), VCD_DIR)


@pytest.mark.parametrize("P", RATES)
def test_can_bus_off(P):
    cc.check_bus_off(run_iss(cc.case_bus_off(P)), VCD_DIR)


@pytest.mark.parametrize("P", RATES)
def test_can_overload(P):
    cc.check_overload(run_iss(cc.case_overload(P)), VCD_DIR)


@pytest.mark.parametrize("P", RATES)
def test_can_glitch(P):
    cc.check_exchange(run_iss(cc.case_glitch(P)), VCD_DIR)


def test_can_overrun():
    cc.check_overrun(run_iss(cc.case_overrun(120)))


# The other node's clock may be off by CLAIM_PPM against ours (both ways, longest frames).
# Beyond that there is margin: a sweep passed at +-20000 ppm at all three rates; the first
# failure seen at 500 kbit/s was at -25000 ppm.
CLAIM_PPM = 10000


@pytest.mark.parametrize("P", RATES)
@pytest.mark.parametrize("ppm", [CLAIM_PPM, -CLAIM_PPM])
def test_can_clock_offset(P, ppm):
    cc.check_exchange(run_iss(cc.case_offset(P, ppm)), VCD_DIR)


@pytest.mark.parametrize("P", RATES)
def test_can_busy_threads(P):
    """A fourth thread computes all the time; the traffic is as clean as without it."""
    run = run_iss(cc.case_mixed(P, 77, busy=1))
    cc.check_exchange(run, VCD_DIR)
    assert run.word("work") > 1000


LOOP_DELAY = 15         # cycles = 250 ns, about the maximum in transceiver data sheets


@pytest.mark.parametrize("P", RATES)
def test_can_transceiver_delay(P):
    """Random traffic and arbitration with a slow transceiver at the chip."""
    cc.check_exchange(run_iss(cc.with_delay(cc.case_mixed(P, 5), LOOP_DELAY)), VCD_DIR)
    pairs = cc.neighbours(random.Random(P))[1::4]
    run = run_iss(cc.with_delay(cc.case_arbitration(P, pairs, "arb_slow"), LOOP_DELAY))
    cc.check_arbitration(run, pairs, VCD_DIR)


@pytest.mark.parametrize("P", RATES)
def test_can_close_starts(P):
    """Another node starts anywhere from two bits before the chip would to a third of a bit
    after: it waits, or joins on that node's bit grid and arbitrates. (In an earlier version the
    chip was up to 17 cycles late for some of these phases.)"""
    delta = round(run_iss(cc.case_close_starts(P, [0])).mon.frames[0].t) - cc.READY
    every = list(range(-2 * P, P // 3, P // 12))
    for ds in (every[::2], every[1::2]):
        cc.check_close_starts(run_iss(cc.case_close_starts(P, ds, delta)), ds, delta)
