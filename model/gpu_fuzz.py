"""GPU fuzzing of the golden model and coverage-directed seed selection.

    python model/gpu_fuzz.py --seeds 100000 --check 2000 --out test/selected_seeds.txt

1. Generates `--seeds` random programs (CPU, parallel processes).
2. Runs them all on the GPU batch ISS, recording coverage features per program.
3. Cross-checks a random sample of `--check` programs against the Python ISS (CPU, parallel):
   the two independent models must reach identical final states.
4. Picks, by greedy set cover, the seeds that together cover every feature any program hit,
   and writes them (one per line) for the RTL lockstep: RANDOM_SEEDS=$(paste -sd, FILE).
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
from metronome.gpu_iss import BatchISS, feature_names, greedy_cover  # noqa: E402
from metronome.iss import Machine  # noqa: E402
from metronome.rgen import gen_program  # noqa: E402


def _gen(seed):
    p = gen_program(seed)
    return (np.array(p.imem + [0] * (1024 - len(p.imem)), dtype=np.int64),
            np.array(p.dmem + [0] * (1024 - len(p.dmem)), dtype=np.int64),
            np.array(p.start_pc, dtype=np.int64))


def _python_final(seed):
    p = gen_program(seed)
    m = Machine()
    m.load_imem(p.imem)
    m.load_dmem(p.dmem)
    m.start_pc = list(p.start_pc)
    m.enable(p.mask)
    m.run_until_halted(200_000)
    return seed, (m.regs, m.pc, m.status, m.dmem, m.gpio_out, m.gpio_oe)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=100_000)
    ap.add_argument("--first", type=int, default=0)
    ap.add_argument("--batch", type=int, default=25_000)
    ap.add_argument("--check", type=int, default=2000)
    ap.add_argument("--jobs", type=int, default=int(os.popen(
        os.path.join(os.path.dirname(__file__), "..", "scripts", "jobs.sh") + " 400").read()))
    ap.add_argument("--out", default="test/selected_seeds.txt")
    a = ap.parse_args()
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    seeds = list(range(a.first, a.first + a.seeds))
    check = set(random.Random(1).sample(seeds, min(a.check, len(seeds))))

    t0 = time.time()
    with Pool(a.jobs) as pool:
        # Python-ISS reference runs for the cross-check sample, in the background
        ref_async = pool.map_async(_python_final, sorted(check), chunksize=8)
        feats, finals = [], {}
        for b0 in range(0, len(seeds), a.batch):
            bs = seeds[b0:b0 + a.batch]
            tg = time.time()
            gen = pool.map(_gen, bs, chunksize=64)
            im = torch.from_numpy(np.stack([g[0] for g in gen]))
            dm = torch.from_numpy(np.stack([g[1] for g in gen]))
            sp = torch.from_numpy(np.stack([g[2] for g in gen]))
            tr = time.time()
            g = BatchISS(im, dm, sp, device=dev).run(200_000)
            if dev == "cuda":
                torch.cuda.synchronize()
            print(f"batch {b0 // a.batch}: {len(bs)} programs, generate {tr - tg:.1f}s, "
                  f"GPU run {time.time() - tr:.1f}s ({g.cycle} cycles, "
                  f"{int(g.retired.sum())} instructions)", flush=True)
            feats.append(g.feat.cpu())
            for i, s in enumerate(bs):
                if s in check:
                    finals[s] = (g.regs[i].tolist(), g.pc[i].tolist(), g.status[i].tolist(),
                                 g.dmem[i].tolist(), int(g.gpio_out[i]), int(g.gpio_oe[i]))
            del g, im, dm, sp
        ref = ref_async.get()

    bad = [s for s, st in ref if finals[s] != st]
    print(f"cross-check: {len(ref)} programs on both models, {len(bad)} disagree"
          + (f": {bad[:10]}" if bad else ""))
    feat = torch.cat(feats)
    names = feature_names()
    hit = feat.any(0)
    counts = feat.sum(0)
    picked, covered = greedy_cover(feat.to(dev))
    first = feat[:len(picked)].any(0)
    print(f"features hit by any program: {int(hit.sum())}/{len(names)}; "
          f"{len(picked)} picked seeds cover all of them; the first {len(picked)} sequential "
          f"seeds cover {int(first.sum())}")
    rare = sorted(((int(counts[i]), names[i]) for i in range(len(names)) if hit[i]))[:8]
    print("rarest features (programs hitting them):", ", ".join(f"{n} {c}" for c, n in rare))
    never = [names[i] for i in range(len(names)) if not hit[i]]
    print(f"never hit ({len(never)}):", ", ".join(never[:20]) + (" ..." if len(never) > 20 else ""))
    with open(a.out, "w") as f:
        f.writelines(f"{seeds[i]}\n" for i in picked)
    print(f"wrote {len(picked)} seeds to {a.out}; total {time.time() - t0:.0f}s")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
