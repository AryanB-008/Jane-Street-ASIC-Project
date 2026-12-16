"""The GPU batch ISS (independent implementation) must match the Python ISS exactly."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
torch = pytest.importorskip("torch")
from metronome.gpu_iss import BatchISS, F_PORT, NFEAT, feature_names  # noqa: E402
from metronome.iss import Machine  # noqa: E402
from metronome.rgen import gen_program  # noqa: E402


def python_run(p):
    m = Machine()
    m.load_imem(p.imem)
    m.load_dmem(p.dmem)
    m.start_pc = list(p.start_pc)
    m.enable(p.mask)
    m.run_until_halted(200_000)
    return m


def compare(seeds, device):
    progs = [gen_program(s) for s in seeds]
    g = BatchISS([p.imem for p in progs], [p.dmem for p in progs],
                 [p.start_pc for p in progs], device=device).run(200_000)
    bad = []
    for i, (s, p) in enumerate(zip(seeds, progs)):
        m = python_run(p)
        regs = g.regs[i].tolist()
        same = (regs == m.regs and g.pc[i].tolist() == m.pc and g.status[i].tolist() == m.status
                and g.dmem[i].tolist() == m.dmem and int(g.gpio_out[i]) == m.gpio_out
                and int(g.gpio_oe[i]) == m.gpio_oe)
        if not same:
            bad.append(s)
    return bad, g


@pytest.mark.parametrize("device", ["cpu"] + (["cuda"] if torch.cuda.is_available() else []))
def test_matches_python_iss(device):
    bad, g = compare(range(64), device)
    assert not bad, f"seeds where the models disagree: {bad}"
    assert g.feat.any(0).sum() > 50


def test_feature_names_cover_layout():
    assert len(feature_names()) == NFEAT


# ------------------------------------------------------------------ timed ports
from metronome.gpu_iss import HASH_MUL, port_snapshot, python_port_snapshot  # noqa: E402
from metronome.rgen_ports import gen_port_program  # noqa: E402
from test_ports import prog, cfg, setreg, BASE, R_PORT  # noqa: E402
from metronome import ports as P  # noqa: E402
from metronome.enc import EBREAK, li, lw  # noqa: E402

M64 = (1 << 64) - 1


def _hand_programs():
    """A few of the hand-written port programs (test/test_core_ports.py style), with inputs."""
    def wrap(*items):
        return prog(li(R_PORT, BASE), *items, EBREAK)
    return [
        (wrap(setreg(P.CFG, cfg(out=0)), setreg(P.OUT_VAL, 1), setreg(P.OUT_AT, 300),
              setreg(P.OUT_VAL, 0), setreg(P.OUT_AT, 10)), None),
        (wrap(setreg(P.PERIOD, 7), setreg(P.WIDTH, 13), setreg(P.CFG, cfg(out=0, lsb=1)),
              setreg(P.START_AT, 400), setreg(P.TX, 0x1A5B)), None),
        (wrap(setreg(P.PERIOD, 8), setreg(P.WIDTH, 8),
              setreg(P.CFG, cfg(out=10, inp=10, clk=11, clk_en=1, cpol=1, cpha=0)),
              setreg(P.TX, 0x96), setreg(P.TX, 0x3C), lw(5, R_PORT, P.RX), lw(6, R_PORT, P.RX)),
         None),
        (wrap(setreg(P.CFG, cfg(inp=9)), setreg(P.WAIT, P.WAIT_FALL),
              lw(5, R_PORT, P.EVENT_TIME)), {0: 1 << 9, 301: 0}),
        (wrap(setreg(P.PERIOD, 4), setreg(P.WIDTH, 2),
              setreg(P.CFG, cfg(out=8, od=1, idle=1, lsb=1)),
              setreg(P.START_AT, 300), setreg(P.TX, 0b10)), None),
        (wrap(setreg(P.PERIOD, 2), setreg(P.WIDTH, 8), setreg(P.CFG, cfg(out=0, lsb=1)),
              setreg(P.CRC_CFG, 31 | (1 << 5) | (1 << 7)), setreg(P.CRC_POLY, 0xEDB88320),
              setreg(P.CRC_VALUE, 0xFFFFFFFF),
              [x for b in (0x31, 0x32, 0x33, 0) for x in setreg(P.TX, b)],
              lw(6, R_PORT, P.CRC_VALUE)), None),
        # edge capture (Plan 3 Task 2): port 1 sniffs port 0's out pin (pops 2, overflows),
        # and an input pin with one-cycle pulses
        (wrap(setreg(P.CFG, cfg(inp=0, en=0), port=1),
              setreg(P.CFG, cfg(inp=0, en=0) | 1 << 30, port=1),
              setreg(P.PERIOD, 3), setreg(P.WIDTH, 16), setreg(P.CFG, cfg(out=0, lsb=1, idle=1)),
              setreg(P.TX, 0x5A3C), lw(5, R_PORT, P.RX + 0x100), lw(6, R_PORT, P.RX + 0x100)),
         None),
        (wrap(setreg(P.CFG, cfg(inp=9, out=1)), setreg(P.CFG, cfg(inp=9, out=1) | 1 << 30),
              lw(5, R_PORT, P.RX), lw(6, R_PORT, P.RX)),
         {0: 0, 200: 1 << 9, 201: 0, 202: 1 << 9, 300: 0, 301: 1 << 9, 302: 0, 500: 1 << 9}),
    ]


def _python_ports(imem, dmem, start_pc, mask, inputs, cycles):
    m = Machine()
    m.load_imem(imem)
    m.load_dmem(dmem)
    m.start_pc = list(start_pc)
    m.enable(mask)
    h = 0
    for c in range(cycles):
        if inputs and c in inputs:
            m.gpio_in = inputs[c]
        m.step()
        h = (h * HASH_MUL + (m.pad_out_val | (m.pad_out_oe << 15)) + 1) & M64
    return (m.regs, m.pc, m.status, m.dmem, m.gpio_out, m.gpio_oe, python_port_snapshot(m), h)


@pytest.mark.parametrize("device", ["cpu"] + (["cuda"] if torch.cuda.is_available() else []))
def test_ports_match_python_iss(device):
    """Final state AND the registered pads in every cycle (hashed) must agree, on hand-written
    port programs and random ones (metronome.rgen_ports), compared at a fixed cycle."""
    # short: each step is ~1500 small tensor ops (launch-bound on CUDA); the long runs are
    # model/gpu_port_fuzz.py
    cycles = 900
    hand = _hand_programs()
    rnd = [gen_port_program(s) for s in range(8)]
    lanes = ([(w, [], [0, 0, 0, 0], 1, inp) for w, inp in hand] +
             [(p.imem, p.dmem, p.start_pc, p.mask, p.inputs) for p in rnd])
    g = BatchISS([w + [0] * (1024 - len(w)) for w, *_ in lanes],
                 [d + [0] * (1024 - len(d)) for _, d, *_ in lanes],
                 [s for _, _, s, *_ in lanes], mask=[x[3] for x in lanes], device=device,
                 ports=True, inputs=[x[4] for x in lanes]).run_cycles(cycles)
    bad = []
    for i, lane in enumerate(lanes):
        exp = _python_ports(*lane, cycles)
        got = (g.regs[i].tolist(), g.pc[i].tolist(), g.status[i].tolist(), g.dmem[i].tolist(),
               int(g.gpio_out[i]), int(g.gpio_oe[i]), port_snapshot(g, i),
               int(g.trace_hash[i]) & M64)
        if got != exp:
            bad.append(i)
    assert not bad, f"lanes where the models disagree: {bad}"
    assert g.feat[:, F_PORT:].any(0).sum() > 60



@pytest.mark.parametrize("device", ["cpu"] + (["cuda"] if torch.cuda.is_available() else []))
def test_plan3_port_features_match_python_iss(device):
    """Plan 3 Task 1 (start on event, STATUS[10], OUT_AT at the wrap edge, GPIO set/clear):
    the hand-written programs of test_ports_plan3.py on both models, every cycle's pads."""
    from test_ports_plan3 import PLAN3_PROGRAMS
    cycles = 1400
    lanes = [(prog(li(R_PORT, BASE), w, EBREAK), [], [0, 0, 0, 0], 1, inp)
             for w, inp in PLAN3_PROGRAMS.values()]
    g = BatchISS([w + [0] * (1024 - len(w)) for w, *_ in lanes],
                 [[0] * 1024 for _ in lanes], [s for _, _, s, *_ in lanes],
                 mask=[x[3] for x in lanes], device=device, ports=True,
                 inputs=[x[4] for x in lanes]).run_cycles(cycles)
    bad = []
    for i, lane in enumerate(lanes):
        exp = _python_ports(*lane, cycles)
        got = (g.regs[i].tolist(), g.pc[i].tolist(), g.status[i].tolist(), g.dmem[i].tolist(),
               int(g.gpio_out[i]), int(g.gpio_oe[i]), port_snapshot(g, i),
               int(g.trace_hash[i]) & M64)
        if got != exp:
            bad.append(list(PLAN3_PROGRAMS)[i])
    assert not bad, f"programs where the models disagree: {bad}"
    names = feature_names()
    hit = {names[j] for j in range(F_PORT, len(names)) if g.feat[:, j].any()}
    for f in ("soe:armed", "soe:event_arms_start", "soe:start_on_time", "soe:start_late",
              "soe:timeout_keeps_hold", "soe:hold_ended_by_start_at", "soe:hold_ended_by_wait",
              "soe:word_held", "soe:event_at_arm_cycle", "status:wait_armed_read",
              "out_at:wrap_edge", "gpio:out_set", "gpio:out_clr", "gpio:oe_set", "gpio:oe_clr",
              "gpio:alias_subword"):
        assert f in hit, f


@pytest.mark.parametrize("device", ["cpu"] + (["cuda"] if torch.cuda.is_available() else []))
def test_extclk_features_match_python_iss(device):
    """Plan 3 Task 3 (external clock, framing, stretching): the programs of test_extclk.py
    on both models, every cycle's pads and the final port state."""
    from test_extclk import EXT_PROGRAMS
    cycles = 1500
    lanes = [(prog(li(R_PORT, BASE), w, EBREAK), [], [0, 0, 0, 0], 1, inp)
             for w, inp in EXT_PROGRAMS.values()]
    g = BatchISS([w + [0] * (1024 - len(w)) for w, *_ in lanes],
                 [[0] * 1024 for _ in lanes], [s for _, _, s, *_ in lanes],
                 mask=[x[3] for x in lanes], device=device, ports=True,
                 inputs=[x[4] for x in lanes]).run_cycles(cycles)
    bad = []
    for i, lane in enumerate(lanes):
        exp = _python_ports(*lane, cycles)
        got = (g.regs[i].tolist(), g.pc[i].tolist(), g.status[i].tolist(), g.dmem[i].tolist(),
               int(g.gpio_out[i]), int(g.gpio_oe[i]), port_snapshot(g, i),
               int(g.trace_hash[i]) & M64)
        if got != exp:
            bad.append(list(EXT_PROGRAMS)[i])
    assert not bad, f"programs where the models disagree: {bad}"
    names = feature_names()
    hit = {names[j] for j in range(F_PORT, len(names)) if g.feat[:, j].any()}
    missing = [f for f in names if f.startswith("ext:") and f not in hit and
               f not in ("ext:edge_at_load_cycle",)]
    assert not missing, missing
