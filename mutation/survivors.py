#!/usr/bin/env python3
"""Reads mcy databases made by scripts/mutation.sh.

    survivors.py <work/mt_x>                 surviving mutants of one module, with source lines
    survivors.py --summary <work/mt_x> ...   kill-rate table
    survivors.py --check <work/mt_x>         fail if the unmutated reference was "killed"
    survivors.py --forget-pass <work/mt_x>   drop survived sim/sys results (UPGRADE_FROM)
"""
import os
import re
import sqlite3
import sys
from collections import Counter

TAGS = ("KILLED", "KILLED_SYS", "SURVIVED_EQUIV", "SURVIVED_GAP", "SURVIVED_UNKNOWN")


def load(d):
    db = sqlite3.connect(os.path.join(d, "database", "db.sqlite3"))
    # mcy's mutation list starts with "-mode none" (the unmutated reference): not a mutant
    muts = {mid: m for mid, m in db.execute("SELECT mutation_id, mutation FROM mutations")
            if "-mode none" not in m}
    tags = {}
    for mid, tag in db.execute("SELECT mutation_id, tag FROM tags"):
        if mid in muts:
            tags[mid] = tag
    return muts, tags


def summary(dirs):
    """killed = lockstep + full-chip; 'lockstep' = by the fast lockstep suite alone."""
    print(f"{'module':10s} {'mutants':>7s} {'killed':>6s} {'(lockstep':>9s} {'+chip)':>6s} "
          f"{'equiv':>5s} {'gap':>4s} {'unkn':>4s} {'untested':>8s} {'kill rate':>9s} "
          f"{'lockstep only':>13s} {'excl. equiv':>11s}")
    for d in dirs:
        muts, tags = load(d)
        c = Counter(tags.values())
        n = len(muts)
        k1, ks, e = c["KILLED"], c["KILLED_SYS"], c["SURVIVED_EQUIV"]
        k = k1 + ks
        done = sum(c[t] for t in TAGS)
        pct = lambda a, b: 100.0 * a / b if b else 0.0  # noqa: E731
        print(f"{os.path.basename(d.rstrip('/')):10s} {n:7d} {k:6d} {k1:9d} {ks:6d} {e:5d} "
              f"{c['SURVIVED_GAP']:4d} {c['SURVIVED_UNKNOWN']:4d} {n - done:8d} "
              f"{pct(k, done):8.1f}% {pct(k1, done):12.1f}% {pct(k, done - e):10.1f}%")


def survivors(d):
    muts, tags = load(d)
    cache = {}
    for want in ("SURVIVED_GAP", "SURVIVED_UNKNOWN", "SURVIVED_EQUIV"):
        rows = [mid for mid, t in sorted(tags.items()) if t == want]
        print(f"== {want}: {len(rows)}")
        for mid in rows:
            m = muts[mid]
            mode = re.search(r"-mode (\S+)", m).group(1)
            what = " ".join(x for x in (_opt(m, "cell"), _opt(m, "port"), _opt(m, "portbit"),
                                        _opt(m, "wire"), _opt(m, "wirebit")) if x)
            srcs = re.findall(r"-src (\S+?):(\d+)\.", m)
            loc = ""
            if srcs:
                f, line = srcs[-1]
                if f not in cache:
                    try:
                        with open(f) as fh:
                            cache[f] = fh.read().split("\n")
                    except OSError:
                        cache[f] = []
                text = cache[f][int(line) - 1].strip() if int(line) <= len(cache[f]) else ""
                loc = f"{os.path.basename(f)}:{line}  {text[:90]}"
            print(f"  #{mid:<4d} {mode:6s} {what}\n        {loc}")
        print()


def _opt(m, name):
    r = re.search(rf"-{name} (\S+)", m)
    # Yosys cell names embed the absolute source path: keep the file name only
    return f"{name}={re.sub(r'/[^ ]*/', '', r.group(1))}" if r else ""


def check(d):
    """The unmutated reference ("-mode none") must survive, else the kill test is broken."""
    db = sqlite3.connect(os.path.join(d, "database", "db.sqlite3"))
    bad = db.execute("SELECT COUNT(*) FROM tags JOIN mutations USING (mutation_id) WHERE "
                     "mutation LIKE '%-mode none%' AND tag = 'KILLED'").fetchone()[0]
    if bad:
        sys.exit(f"{d}: the UNMUTATED design was 'killed': the kill test itself is broken")


def forget_pass(d):
    """Drop the 'survived' (PASS) results of the sim/sys tests, so mcy re-runs them."""
    db = sqlite3.connect(os.path.join(d, "database", "db.sqlite3"))
    db.execute("DELETE FROM results WHERE test IN ('sim', 'sys') AND result = 'PASS'")
    db.commit()


if __name__ == "__main__":
    if sys.argv[1] == "--forget-pass":
        forget_pass(sys.argv[2])
    elif sys.argv[1] == "--check":
        check(sys.argv[2])
    elif sys.argv[1] == "--summary":
        summary(sys.argv[2:])
    else:
        survivors(sys.argv[1])
