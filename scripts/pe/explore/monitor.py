#!/usr/bin/env python3
"""Run the TT hardening (same command as tt-gds-action) and report progress as GitHub
annotations, which can be read through the public check-runs API without logging in.

Used by .github/workflows/explore.yml (branch explore-routing). Also usable locally as a log
parser:  monitor.py --parse <runs/wokwi dir>   (prints the state it would report).

Annotations (GitHub allows 10 notices per step): one after global routing, one after detailed-
routing iteration 0, one after iteration 1 (with a violation location breakdown), then a few
progress notices; the final summary is written by summary.py in a separate step.
State is kept in explore_state.json for summary.py.
"""
import glob
import json
import os
import re
import signal
import subprocess
import sys
import time

RUN = "runs/wokwi"
SRAM_W, SRAM_H = 416.64, 336.46  # RM_IHPSG13_1P_1024x32_c2_bm_bist LEF SIZE


def first(pattern):
    m = sorted(glob.glob(pattern))
    return m[0] if m else None


def read(path):
    try:
        with open(path, errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def parse_grt(run):
    log = first(f"{run}/*-openroad-globalrouting/openroad-globalrouting.log")
    if not log:
        return None
    txt = read(log)
    if "Total wirelength" not in txt:
        return None
    rep = txt[txt.rfind("Final congestion report"):]
    res = {}
    for m in re.finditer(r"^(Metal\d|Total)\s+(\d+)\s+(\d+)\s+([\d.]+)%\s+(\d+)\s*/\s*(\d+)\s*/\s*(\d+)",
                         rep, re.M):
        res[m.group(1)] = {"res": int(m.group(2)), "dem": int(m.group(3)),
                           "use": float(m.group(4)), "ovf": int(m.group(7))}
    m = re.search(r"Total wirelength: (\d+)", rep)
    res["wl"] = int(m.group(1)) if m else None
    m = re.search(r"Global routing runtime = (\S+)", txt)
    res["rt"] = m.group(1) if m else None
    res["cross"] = guides_in_macros(os.path.join(os.path.dirname(log), "after_grt.guide"))
    met = os.path.join(os.path.dirname(log), "or_metrics_out.json")
    try:
        mj = json.load(open(met))
        res["util"] = mj.get("design__instance__utilization")
        res["util_std"] = mj.get("design__instance__utilization__stdcell")
        res["rep_buf"] = mj.get("design__instance__count__class:timing_repair_buffer")
        res["std_area"] = mj.get("design__instance__area__stdcell")
    except Exception:
        pass
    return res


def guides_in_macros(path):
    """Global-routing guide boxes lying inside an SRAM (no layer there is really routable):
    the detours that become stuck Metal4 shorts in detailed routing."""
    if not os.path.exists(path):
        return None
    boxes = macro_boxes()
    cnt = {}
    nets = set()
    net = None
    with open(path) as f:
        for line in f:
            s = line.split()
            if len(s) == 1 and s[0] not in "()":
                net = s[0]
                continue
            if len(s) != 5:
                continue
            x0, y0, x1, y1 = (int(v) / 1000 for v in s[:4])
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            for k, (a, b, c, d) in boxes.items():
                if a + 8 <= cx <= c - 8 and b + 8 <= cy <= d - 8:
                    key = f"{k}:{s[4]}"
                    cnt[key] = cnt.get(key, 0) + 1
                    nets.add(net)
    cnt["nets"] = len(nets)
    return cnt


def grt_str(g):
    parts = []
    if g.get("util") is not None:
        parts.append(f"util={g['util']*100:.1f}% std_util={g.get('util_std', 0)*100:.1f}% "
                     f"std_area={g.get('std_area', 0):.0f} repair_bufs={g.get('rep_buf')}")
    t = g.get("Total", {})
    parts.append(f"grt_overflow={t.get('ovf')}")
    for l in ("Metal1", "Metal2", "Metal3", "Metal4"):
        if l in g:
            parts.append(f"{l[0]}{l[-1]}={g[l]['use']:.1f}%/ov{g[l]['ovf']}/res{g[l]['res']}")
    parts.append(f"wl={g.get('wl')} grt_runtime={g.get('rt')} in_macro_guides={g.get('cross')}")
    return " ".join(parts)


def parse_drt(run):
    log = first(f"{run}/*-openroad-detailedrouting/openroad-detailedrouting.log")
    if not log:
        return None
    txt = read(log)
    if "Number of violations" not in txt:
        # the step log can stay empty (buffered) while the step runs: use the flow's stdout
        out = read(os.environ.get("MONITOR_STDOUT", "harden.log"))
        k = out.rfind("Running 'OpenROAD.DetailedRouting'")
        if k >= 0:
            txt = out[k:]
    viols, times, tables = [], [], []
    for m in re.finditer(r"Number of violations = (\d+)\.", txt):
        viols.append(int(m.group(1)))
        rest = txt[m.end():m.end() + 2500]
        # per-layer table up to the DRT-0267 runtime line
        tab = rest.split("[INFO DRT-0267]")[0]
        tables.append(tab)
        t = re.search(r"elapsed time = (\d+):(\d+):(\d+)", rest)
        times.append(int(t.group(1)) * 60 + int(t.group(2)) + int(t.group(3)) / 60 if t else None)
    done = "Complete detail routing" in txt or "DRT-0198" in txt
    return {"viols": viols, "iter_min": times, "last_table": compact_table(tables[-1]) if tables else "",
            "done": done, "dir": os.path.dirname(log)}


def compact_table(tab):
    lines = [l for l in tab.splitlines() if l.strip()]
    hdr = None
    out = []
    for l in lines:
        if l.startswith("Viol/Layer"):
            hdr = l.split()[1:]
            continue
        if hdr is None:
            continue
        m = re.match(r"^([A-Za-z][A-Za-z ]*?)\s{2,}([\d\s]+)$", l)
        if not m:
            continue
        nums = [int(x) for x in m.group(2).split()]
        for layer, n in zip(hdr, nums):
            if n:
                out.append((n, f"{layer}:{m.group(1).strip()}={n}"))
    out.sort(reverse=True)
    return " ".join(s for _, s in out[:8])


def macro_boxes():
    boxes = {}
    try:
        cfg = json.load(open("src/config.json"))
        for _, mv in cfg.get("MACROS", {}).items():
            for inst, p in mv.get("instances", {}).items():
                x, y = p["location"]
                w, h = (SRAM_H, SRAM_W) if p.get("orientation", "N") in ("E", "W", "FE", "FW", "R90", "R270") else (SRAM_W, SRAM_H)
                key = "imem" if "imem" in inst else ("dmem" if "dmem" in inst else inst)
                boxes[key] = (x, y, x + w, y + h)
    except Exception:
        pass
    return boxes


def parse_drc_file(path, boxes):
    """Bin a DRT violation report by layer/type/region; also a coarse 8x4 heat map."""
    txt = read(path)
    if not txt:
        return None
    cur_type, cur_src = None, ""
    bins, srcs, heat = {}, {}, [[0] * 8 for _ in range(4)]
    n = 0
    for line in txt.splitlines():
        s = line.strip()
        if s.startswith("violation type:"):
            cur_type = s.split(":", 1)[1].strip()
            cur_src = ""
        elif s.startswith("srcs:"):
            cur_src = s[5:]
        elif s.startswith("bbox"):
            m = re.search(r"\(\s*([-\d.]+),\s*([-\d.]+)\s*\)\s*-\s*\(\s*([-\d.]+),\s*([-\d.]+)\s*\)\s*on Layer\s+(\S+)", s)
            if not m:
                continue
            x = (float(m.group(1)) + float(m.group(3))) / 2
            y = (float(m.group(2)) + float(m.group(4))) / 2
            layer = m.group(5)
            reg = "core"
            for k, (x0, y0, x1, y1) in boxes.items():
                if x0 <= x <= x1 and y0 <= y <= y1:
                    reg = k
                    break
                if x0 - 15 <= x <= x1 + 15 and y0 - 15 <= y <= y1 + 15:
                    reg = k + "_edge"
            key = f"{layer}:{cur_type}@{reg}"
            bins[key] = bins.get(key, 0) + 1
            kinds = set()
            for tok in cur_src.split():
                kinds.add(tok.split(":")[0])
            if "obs" in kinds or "blockage" in kinds:
                srcs["with_obs"] = srcs.get("with_obs", 0) + 1
            if any("pin" in k.lower() or "iterm" in k.lower() or "inst" in k.lower() for k in kinds):
                srcs["with_pin"] = srcs.get("with_pin", 0) + 1
            if "special" in cur_src.lower() or "VPWR" in cur_src or "VGND" in cur_src:
                srcs["with_pwr"] = srcs.get("with_pwr", 0) + 1
            gx = min(7, max(0, int(x / 1724.16 * 8)))
            gy = min(3, max(0, int(y / 710.64 * 4)))
            heat[3 - gy][gx] += 1
            n += 1
    top = sorted(bins.items(), key=lambda kv: -kv[1])[:8]
    return {"n": n, "top": " ".join(f"{k}={v}" for k, v in top), "srcs": srcs,
            "heat": "/".join(",".join(str(c) for c in row) for row in heat)}


def latest_drc(drt):
    if not drt:
        return None
    files = [f for f in glob.glob(f"{drt['dir']}/**/*", recursive=True)
             if os.path.isfile(f) and (f.endswith(".rpt") or ".drc" in os.path.basename(f))]
    files = [f for f in files if os.path.getsize(f) > 0]
    return max(files, key=os.path.getmtime) if files else None


def flow_step(run):
    dirs = sorted(d for d in glob.glob(f"{run}/[0-9]*-*") if os.path.isdir(d))
    return os.path.basename(dirs[-1]) if dirs else "-"


def state_now(run, t0):
    st = {"elapsed_min": round((time.time() - t0) / 60, 1), "step": flow_step(run)}
    g = parse_grt(run)
    if g:
        st["grt"] = g
    d = parse_drt(run)
    if d:
        st["drt"] = d
    return st


def drt_str(d):
    v = d["viols"]
    t = [x for x in d["iter_min"] if x is not None]
    hist = ",".join(str(x) for x in v)
    return (f"drt_iters={len(v)} drt_iter0={v[0] if v else None} drt_last={v[-1] if v else None} "
            f"drt_min={sum(t):.0f} [{hist}] last:{d['last_table']}")


def main():
    if len(sys.argv) > 2 and sys.argv[1] == "--parse":
        st = state_now(sys.argv[2], time.time())
        if st.get("drt"):
            f = latest_drc(st["drt"])
            if f:
                st["drc_bins"] = parse_drc_file(f, macro_boxes())
                st["drc_file"] = f
        print(json.dumps(st, indent=1))
        if st.get("grt"):
            print(grt_str(st["grt"]))
        if st.get("drt"):
            print(drt_str(st["drt"]))
        return 0

    V = os.environ.get("VARIANT", "local")
    budget = float(os.environ.get("BUDGET_MIN", "320"))
    opts = {}
    if os.path.exists("explore_monitor.json"):
        opts = json.load(open("explore_monitor.json"))
    stall_iter = opts.get("stall_min_iter", 10)
    stall_ratio = opts.get("stall_ratio", 0.97)
    stall_floor = opts.get("stall_floor", 300)
    max_grt_ovf = opts.get("abort_grt_overflow")  # None: never abort on GRT
    stop_after = opts.get("stop_after")  # "grt" or "drt:<n>" = probe run, stop early

    notices = [0]

    def notice(msg, kind="notice"):
        if kind == "notice":
            if notices[0] >= 9:
                print(f"[annotation suppressed] {msg}", flush=True)
                return
            notices[0] += 1
        print(f"::{kind} title={V}::{msg}", flush=True)

    t0 = time.time()
    cmd = os.environ.get("HARDEN_CMD", "./tt/tt_tool.py --harden $TT_ARGS")
    log = open("harden.log", "w")
    p = subprocess.Popen(cmd, shell=True, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    sent_grt = False
    sent_iters = set()
    report_at = {0, 1, 3, 6, 10, 15, 22, 32, 45, 63}
    abort = None
    st = {}
    while True:
        rc = p.poll()
        st = state_now(RUN, t0)
        g = st.get("grt")
        if g and not sent_grt:
            sent_grt = True
            notice(f"GRT @{st['elapsed_min']}min: " + grt_str(g))
            if stop_after == "grt":
                abort = "probe: stop after GRT"
            if max_grt_ovf is not None and g.get("Total", {}).get("ovf", 0) > max_grt_ovf:
                abort = f"GRT overflow {g['Total']['ovf']} > {max_grt_ovf}"
        d = st.get("drt")
        if d and d["viols"]:
            k = len(d["viols"]) - 1
            if k in report_at and k not in sent_iters:
                sent_iters.add(k)
                msg = f"DRT iter {k} @{st['elapsed_min']}min: " + drt_str(d)
                if k in (1, 6, 15):
                    f = latest_drc(d)
                    b = parse_drc_file(f, macro_boxes()) if f else None
                    if b:
                        msg += f" | where(n={b['n']}): {b['top']} srcs={b['srcs']} heat8x4={b['heat']}"
                        st["drc_bins"] = b
                notice(msg)
            v = d["viols"]
            if stop_after and stop_after.startswith("drt:") and len(v) > int(stop_after[4:]):
                abort = f"probe: stop after DRT iteration {stop_after[4:]}"
            # after reaching ~0, LibreLane's antenna repair re-runs detailed routing (a jump
            # back to thousands): judge only the latest run, and never once it reached 0
            seg = v
            for i in range(1, len(v)):
                if v[i - 1] < 100 and v[i] > 10 * max(v[i - 1], 1):
                    seg = v[i:]
            if (0 not in v and len(seg) > stall_iter and seg[-1] > stall_floor
                    and seg[-1] >= stall_ratio * seg[-5]):
                abort = f"DRT stalled: {seg[-5]} -> {seg[-1]} over the last 4 iterations"
        if st["elapsed_min"] > budget:
            abort = f"time budget {budget} min reached in step {st['step']}"
        if rc is not None:
            break
        if abort:
            break
        time.sleep(60)
    if abort and p.poll() is None:
        os.killpg(p.pid, signal.SIGTERM)
        time.sleep(20)
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        subprocess.run("docker ps -q | xargs -r docker kill", shell=True)
    st = state_now(RUN, t0)
    d = st.get("drt")
    if d:
        f = latest_drc(d)
        if f:
            st["drc_bins"] = parse_drc_file(f, macro_boxes())
    st["rc"] = p.poll()
    st["abort"] = abort
    json.dump(st, open("explore_state.json", "w"), indent=1)
    if abort:
        print(f"::warning title={V}::ABORTED ({abort}) at {st['elapsed_min']} min, step {st['step']}",
              flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
