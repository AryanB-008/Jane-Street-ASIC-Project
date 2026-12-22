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
