"""GPU fuzzing of the timed ports and coverage-directed seed selection for the port lockstep.

    python model/gpu_port_fuzz.py --seeds 100000 --check 3000 --out test/selected_port_seeds.txt

1. Generates `--seeds` random port programs (metronome.rgen_ports, CPU processes).
2. Runs them all for RUN_CYCLES clocks on the GPU batch ISS with ports (gpu_iss.py), recording
   coverage and a hash of the registered pads (pad_out_val/pad_out_oe) in every cycle.
3. Runs `--check` of them on the Python ISS (iss.py + ports.py, CPU processes, in parallel with
   the GPU) and compares registers, PCs, thread status, DMEM, GPIO, every port's state and the
   pad-trace hash.
4. Greedy set cover over the port features: writes the picked seeds (one per line, after a
   '#' line naming the generator) for the RTL port lockstep.
"""
import argparse
import os
import random
import sys
import time
from multiprocessing import Pool

import numpy as np
import torch

sys.path.insert(0, os.path.dirname(__file__))
from metronome.gpu_iss import (BatchISS, F_PORT, HASH_MUL, feature_names,  # noqa
                               greedy_cover, port_snapshot, python_port_snapshot)
from metronome.iss import Machine  # noqa: E402
from metronome.rgen_ports import RUN_CYCLES, gen_port_program  # noqa: E402

M64 = (1 << 64) - 1
GEN = "metronome.rgen_ports.gen_port_program"


def _gen(seed):
    p = gen_port_program(seed)
    return (np.array(p.imem + [0] * (1024 - len(p.imem)), dtype=np.int64),
            np.array(p.dmem + [0] * (1024 - len(p.dmem)), dtype=np.int64),
            np.array(p.start_pc, dtype=np.int64),
            # only the run's RUN_CYCLES matter (the external clock schedule runs far longer)
            {c: v for c, v in p.inputs.items() if c < RUN_CYCLES})


def python_final(seed, cycles=RUN_CYCLES):
    p = gen_port_program(seed)
    m = Machine()
    m.load_imem(p.imem)
    m.load_dmem(p.dmem)
    m.start_pc = list(p.start_pc)
    m.enable(p.mask)
    h = 0
    for c in range(cycles):
        if c in p.inputs:
            m.gpio_in = p.inputs[c]
        m.step()
        h = (h * HASH_MUL + (m.pad_out_val | (m.pad_out_oe << 15)) + 1) & M64
    return seed, (m.regs, m.pc, m.status, m.dmem, m.gpio_out, m.gpio_oe,
                  python_port_snapshot(m), h)


def gpu_final(g, i):
    return (g.regs[i].tolist(), g.pc[i].tolist(), g.status[i].tolist(), g.dmem[i].tolist(),
            int(g.gpio_out[i]), int(g.gpio_oe[i]), port_snapshot(g, i),
            int(g.trace_hash[i]) & M64)


def run_gpu(seeds, pool, dev, cycles=RUN_CYCLES):
    gen = pool.map(_gen, seeds, chunksize=64)
    im = torch.from_numpy(np.stack([x[0] for x in gen]))
    dm = torch.from_numpy(np.stack([x[1] for x in gen]))
    sp = torch.from_numpy(np.stack([x[2] for x in gen]))
    return BatchISS(im, dm, sp, device=dev, ports=True,
                    inputs=[x[3] for x in gen]).run_cycles(cycles)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=100_000)
    ap.add_argument("--first", type=int, default=0)
    ap.add_argument("--batch", type=int, default=25_000)
    ap.add_argument("--check", type=int, default=3000)
    ap.add_argument("--jobs", type=int, default=int(os.popen(
        os.path.join(os.path.dirname(__file__), "..", "scripts", "jobs.sh") + " 300").read()))
    ap.add_argument("--out", default="test/selected_port_seeds.txt")
    a = ap.parse_args()
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    seeds = list(range(a.first, a.first + a.seeds))
    check = set(random.Random(2).sample(seeds, min(a.check, len(seeds))))

    t0 = time.time()
    lane_cycles = 0
    gpu_time = 0.0
    # two pools: the reference runs must not queue ahead of the program generation
    with Pool(max(1, a.jobs - 4)) as ref_pool, Pool(4) as pool:
        ref_async = ref_pool.map_async(python_final, sorted(check), chunksize=4)
        feats, finals = [], {}
        for b0 in range(0, len(seeds), a.batch):
            bs = seeds[b0:b0 + a.batch]
            tr = time.time()
            g = run_gpu(bs, pool, dev)
            if dev == "cuda":
                torch.cuda.synchronize()
            dt = time.time() - tr
            gpu_time += dt
            lane_cycles += len(bs) * g.cycle
            print(f"batch {b0 // a.batch}: {len(bs)} programs x {g.cycle} cycles in {dt:.1f}s "
                  f"({len(bs) * g.cycle / dt / 1e6:.2f} M lane-cycles/s, "
                  f"{int(g.retired.sum())} instructions); "
                  f"halted {int((g.status != 0).all(1).sum())}/{len(bs)}", flush=True)
            feats.append(g.feat.cpu())
            for i, s in enumerate(bs):
                if s in check:
                    finals[s] = gpu_final(g, i)
            del g
            if dev == "cuda":
                torch.cuda.empty_cache()
        ref = ref_async.get()
    t_ref = time.time() - t0

    bad = [s for s, st in ref if finals[s] != st]
    print(f"cross-check: {len(ref)} programs on both models (final state + every-cycle pad "
          f"hash), {len(bad)} disagree" + (f": {bad[:10]}" if bad else ""))
    feat = torch.cat(feats)
    names = feature_names()
    pf = feat[:, F_PORT:]
    pnames = names[F_PORT:]
    hit = pf.any(0)
    counts = pf.sum(0)
    picked, covered = greedy_cover(pf.to(dev))
    print(f"GPU: {lane_cycles / 1e6:.0f} M lane-cycles in {gpu_time:.0f}s "
          f"({lane_cycles / gpu_time / 1e6:.2f} M/s); total {t_ref:.0f}s")
    print(f"port features hit: {int(hit.sum())}/{len(pnames)}; {len(picked)} picked seeds "
          f"cover all of them; the first {len(picked)} sequential seeds cover "
          f"{int(pf[:len(picked)].any(0).sum())}; all features (core+port) hit: "
          f"{int(feat.any(0).sum())}/{len(names)}")
    rare = sorted(((int(counts[i]), pnames[i]) for i in range(len(pnames)) if hit[i]))[:10]
    print("rarest port features (programs hitting them):",
          ", ".join(f"{n} {c}" for c, n in rare))
    never = [pnames[i] for i in range(len(pnames)) if not hit[i]]
    print(f"never hit ({len(never)}):", ", ".join(never))
    with open(a.out, "w") as f:
        f.write(f"# generator: {GEN}\n")
        f.writelines(f"{seeds[i]}\n" for i in picked)
    print(f"wrote {len(picked)} seeds to {a.out}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
