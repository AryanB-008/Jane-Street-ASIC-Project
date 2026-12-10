"""Random programs with timed-port atoms (gen_program(seed, ports=True)) must terminate on the
ISS, fit their IMEM regions, touch only their own port, and exercise every port register and
the port's corner cases (LATE, WAIT timeout, RX overflow, clock out, CRC feed)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from metronome.decode import decode  # noqa: E402
from metronome.iss import Machine, RUNNING  # noqa: E402
from metronome.rgen import gen_program, REGION_WORDS, PORT_BASE  # noqa: E402
from metronome import ports as P  # noqa: E402


def run(p, max_cycles=400_000, watch=None):
    m = Machine()
    m.load_imem(p.imem)
    m.load_dmem(p.dmem)
    m.start_pc = list(p.start_pc)
    m.enable(p.mask)
    tr = []
    for c in range(max_cycles):
        if c in p.inputs:
            m.gpio_in = p.inputs[c]
        tr.extend(m.step())
        if watch:
            watch(m)
        if all(s != RUNNING for s in m.status) and all(f is None for f in m._inflight):
            return m, tr
    raise TimeoutError(f"seed still running after {max_cycles} cycles: {m.status}")


@pytest.mark.parametrize("seed", range(300))
def test_terminates_and_stays_on_own_port(seed):
    p = gen_program(seed, ports=True)
    for h in range(4):     # every region ends in ebreak padding inside its 256 words
        region = p.imem[h * REGION_WORDS:(h + 1) * REGION_WORDS]
        assert region[-1] == 0 or region[-1] == 0x00100073
    m, tr = run(p)
    for t in tr:
        if PORT_BASE <= t.mem_addr < PORT_BASE + 0x400 and not t.trap:
            assert (t.mem_addr - PORT_BASE) >> 8 == t.hart, t


def test_ports_false_unchanged_shape():
    p = gen_program(5)
    assert p.inputs is None
    assert all(not (PORT_BASE <= t.mem_addr < PORT_BASE + 0x400) for t in run_plain(p))


def run_plain(p):
    m = Machine()
    m.load_imem(p.imem)
    m.load_dmem(p.dmem)
    m.start_pc = list(p.start_pc)
    m.enable(p.mask)
    return m.run_until_halted(200_000)


def test_covers_port_registers_and_corners():
    seen, flags, tx_ports = set(), set(), set()

    def watch(m):
        ps = m.ports.ports
        for k, pt in enumerate(ps):     # port k's bits reach a pad (no lower port owns the pin)
            o = P.cfg_out_pin(pt.cfg)
            if pt.busy and o < 15 and not any(
                    P.cfg_enable(q.cfg) and (P.cfg_out_pin(q.cfg) == o or
                                             (P.cfg_clk_en(q.cfg) and P.cfg_clk_pin(q.cfg) == o))
                    for q in ps[:k]):
                flags.add(f"visible{k}")
        for pt in ps:
            if pt.late: flags.add("late")
            if pt.timed_out: flags.add("timeout")
            if pt.rx_overflow: flags.add("overflow")
            if pt.busy and P.cfg_clk_en(pt.cfg): flags.add("clock")
            if pt.busy and pt.crc.feed == 1: flags.add("crc_tx")
            if pt.busy and pt.crc.feed == 2: flags.add("crc_rx")
            if pt.busy and P.cfg_od(pt.cfg) and P.cfg_out_pin(pt.cfg) >= 7 and \
                    P.cfg_out_pin(pt.cfg) < 15: flags.add("open_drain")
            if pt.wait_fired and not pt.timed_out: flags.add("wait_hit")
            if pt.start_armed: flags.add("start_at")
            if pt.oat_pending: flags.add("out_at")

    for seed in range(60):
        _, tr = run(gen_program(seed, ports=True), watch=watch)
        for t in tr:
            if PORT_BASE <= t.mem_addr < PORT_BASE + 0x400 and not t.trap:
                seen.add((decode(t.insn).op, t.mem_addr & 0xFF))
                if (t.mem_addr & 0xFF) == P.TX:
                    tx_ports.add(t.hart)
    regs = {"lw": [P.CFG, P.PERIOD, P.WIDTH, P.RX, P.STATUS, P.OUT_VAL, P.EVENT_TIME,
                   P.CRC_POLY, P.CRC_VALUE, P.CRC_CFG],
            "sw": [P.CFG, P.PERIOD, P.WIDTH, P.TX, P.STATUS, P.START_AT, P.OUT_VAL, P.OUT_AT,
                   P.WAIT, P.CRC_POLY, P.CRC_VALUE, P.CRC_CFG]}
    expected = {(op, off) for op, offs in regs.items() for off in offs}
    assert expected <= seen, expected - seen
    assert tx_ports == {0, 1, 2, 3}, tx_ports       # every port shifts words, not just port 0
    assert flags >= {"late", "timeout", "overflow", "clock", "crc_tx", "crc_rx", "open_drain",
                     "wait_hit", "start_at", "out_at", "visible0", "visible1", "visible2",
                     "visible3"}, flags
