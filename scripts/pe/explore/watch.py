#!/usr/bin/env python3
"""Read-only watcher: print new annotations / status changes of the check runs of one commit.
usage: watch.py <sha> [interval_s=420]. Unauthenticated public API (60 requests/hour):
one list request per interval + one annotations request per run whose count changed."""
import json
import sys
import time
import urllib.request

R = "https://api.github.com/repos/AryanB-008/Jane-Street-ASIC-Project"
sha = sys.argv[1]
interval = int(sys.argv[2]) if len(sys.argv) > 2 else 420
seen_ann = {}
seen_status = {}
log = open(f"runs/watch_{sha[:7]}.log", "a")


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/vnd.github+json"}), timeout=30) as r:
        return json.load(r)


def out(s):
    print(s, flush=True)
    log.write(time.strftime("%H:%M:%S ") + s + "\n")
    log.flush()


while True:
    try:
        runs = get(f"{R}/commits/{sha}/check-runs?per_page=100")["check_runs"]
    except Exception as e:  # transient
        out(f"poll error {e}")
        time.sleep(interval)
        continue
    pending = 0
    for c in runs:
        name = c["name"]
        st = (c["status"], c["conclusion"])
        if c["status"] != "completed":
            pending += 1
        if seen_status.get(name) != st:
            seen_status[name] = st
            if c["status"] == "completed":
                out(f"STATUS {name}: {c['conclusion']} ({c['started_at']} -> {c['completed_at']})")
        n = c["output"]["annotations_count"]
        if n and n != seen_ann.get(name, 0):
            try:
                anns = get(f"{R}/check-runs/{c['id']}/annotations?per_page=100")
            except Exception as e:
                out(f"ann error {name} {e}")
                continue
            for a in anns[seen_ann.get(name, 0):]:
                out(f"ANN [{a['annotation_level']}] {a['title']}: {a['message']}")
            seen_ann[name] = n
    if runs and pending == 0:
        out("ALL DONE")
        break
    time.sleep(interval)
