"""The GPU batch ISS (independent implementation) must match the Python ISS exactly."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
torch = pytest.importorskip("torch")
from metronome.gpu_iss import BatchISS, NFEAT, feature_names  # noqa: E402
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
