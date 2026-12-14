#!/usr/bin/env python3
"""ngspice check that I2C works electrically on Metronome's uio pads (IHP SG13CMOS5L).

    python3 verif/analog/run.py            # full sweep -> verif/analog/results/
    python3 verif/analog/run.py --quick    # tt corner, 4 mA pad, 2.2k/100p only (smoke test)

Model: the PDK's own IO cell netlist (sg13cmos5l_IOPadInOut4mA / 16mA / 30mA, transistor level,
PSP103 models via OSDI) used open-drain the way our ports use it: c2p tied 0, c2p_en toggled.
Bus: pull-up R to IOVDD (the bus VDD), lumped bus capacitance C on the pad. The uio pins reach
the pad through Tiny Tapeout's digital mux (logic gates, no series resistor), so no series R.

Per (pad, corner, R, C) one transient: pad held low, released (rise), pulled low (fall).
Measures rise 30-70 %, fall 70-30 %, release->70 %, assert->30 %, release->core input (p2c)
high, the static VOL at the bus current, and (DC) VOL at a 3 mA sink. Then checks the I2C
spec (UM10204) and our driver's presets (sw/lib/i2c.c at 60 MHz) against those numbers.
"""
import argparse, csv, itertools, math, os, re, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent


def pdk_dir():
    root = os.environ.get("PDK_ROOT")
    cands = [Path(root)] if root else []
    cands.append(REPO / "tools/pdk")
    try:  # git worktree: tools/ lives in the main checkout
        common = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--path-format=absolute",
                                 "--git-common-dir"], capture_output=True, text=True).stdout.strip()
        cands.append(Path(common).parent / "tools/pdk")
    except OSError:
        pass
    for c in cands:
        p = c / os.environ.get("PDK", "ihp-sg13cmos5l")
        if (p / "libs.tech/ngspice/osdi/psp103.osdi").exists():
            return p
    sys.exit("PDK with compiled OSDI models not found (need libs.tech/ngspice/osdi/psp103.osdi;"
             " build it with libs.tech/verilog-a/openvaf-compile-va.sh)")


PADS = ["4mA", "16mA", "30mA"]
# corner: (model corner, temp C, core VDD, IOVDD = bus VDD)
CORNERS = {"tt": ("mos_tt", 25, 1.20, 3.3), "ss": ("mos_ss", 125, 1.08, 3.0),
           "ff": ("mos_ff", -40, 1.32, 3.6)}
RES = [1000, 2200, 4700, 10000]
CAPS = [50e-12, 100e-12, 200e-12, 400e-12]

CLK = 1 / 60e6        # core clock
SYNC = 3 * CLK        # assumed input synchroniser + sampling slack for the SCL readback
# Presets from sw/lib/i2c.c (merged 5df4287) (cycles): period, sub, q, low, sda_delay, t_cond
PRESETS = {"100k": (640, 2, 320, 1, 105, 372), "400k": (164, 2, 82, 1, 28, 120)}
# UM10204 Table 10: tLOW, tHIGH, tSU;DAT, tVD;DAT max, tSU;STO, tr max, tf max
SPEC = {"100k": dict(tlow=4.7e-6, thigh=4.0e-6, tsudat=250e-9, tvd=3.45e-6, tsusto=4.0e-6,
                     tbuf=4.7e-6, tr=1000e-9, tf=300e-9),
        "400k": dict(tlow=1.3e-6, thigh=0.6e-6, tsudat=100e-9, tvd=0.9e-6, tsusto=0.6e-6,
                     tbuf=1.3e-6, tr=300e-9, tf=300e-9)}
VOL_MAX = 0.4


def netlist(pdk, pad, corner, r, c, t_rel, t_asr, t_end):
    m = pdk / "libs.tech/ngspice/models"
    mc, temp, vdd, vio = CORNERS[corner]
    rescorner = {"tt": "res_typ", "ss": "res_wcs", "ff": "res_bcs"}[corner]
    lo, hi = 0.3 * vio, 0.7 * vio
    step = min(r * c / 100, 1e-9)
    return f"""* I2C open-drain pad {pad} {corner} R={r} C={c}
.lib {m}/cornerMOSlv.lib {mc}
.lib {m}/cornerMOShv.lib {mc}
.lib {m}/cornerDIO.lib dio_tt
.lib {m}/cornerRES.lib {rescorner}
.include {pdk}/libs.ref/sg13cmos5l_io/spice/sg13cmos5l_io.spice
.global sub!
.temp {temp}
Vvdd vdd 0 {vdd}
Viovdd iovdd 0 {vio}
Ven en 0 PWL(0 {vdd} {t_rel} {vdd} {t_rel + 1e-9} 0 {t_asr} 0 {t_asr + 1e-9} {vdd})
Xpad pad 0 p2c en vdd 0 iovdd 0 sg13cmos5l_IOPadInOut{pad}
Rpu iovdd pad {r}
Cbus pad 0 {c}
.tran {step} {t_end}
.control
run
meas tran vol FIND v(pad) AT={t_rel * 0.9}
meas tran tr TRIG v(pad) VAL={lo} RISE=1 TARG v(pad) VAL={hi} RISE=1
meas tran tf TRIG v(pad) VAL={hi} FALL=1 TARG v(pad) VAL={lo} FALL=1
meas tran r30 TRIG v(en) VAL={vdd / 2} FALL=1 TARG v(pad) VAL={lo} RISE=1
meas tran r70 TRIG v(en) VAL={vdd / 2} FALL=1 TARG v(pad) VAL={hi} RISE=1
meas tran f70 TRIG v(en) VAL={vdd / 2} RISE=1 TARG v(pad) VAL={hi} FALL=1
meas tran f30 TRIG v(en) VAL={vdd / 2} RISE=1 TARG v(pad) VAL={lo} FALL=1
meas tran tin TRIG v(en) VAL={vdd / 2} FALL=1 TARG v(p2c) VAL={vdd / 2} RISE=1
meas tran vin FIND v(pad) WHEN v(p2c)={vdd / 2} RISE=1
.endc
.end
"""


def vol_netlist(pdk, pad, corner):
    m = pdk / "libs.tech/ngspice/models"
    mc, temp, vdd, vio = CORNERS[corner]
    return f"""* VOL at 3 mA {pad} {corner}
.lib {m}/cornerMOSlv.lib {mc}
.lib {m}/cornerMOShv.lib {mc}
.lib {m}/cornerDIO.lib dio_tt
.lib {m}/cornerRES.lib res_typ
.include {pdk}/libs.ref/sg13cmos5l_io/spice/sg13cmos5l_io.spice
.global sub!
.temp {temp}
Vvdd vdd 0 {vdd}
Viovdd iovdd 0 {vio}
Xpad pad 0 p2c vdd vdd 0 iovdd 0 sg13cmos5l_IOPadInOut{pad}
Isink iovdd pad 3m
.control
op
print v(pad)
.endc
.end
"""


def ngspice(pdk, text, workdir):
    with tempfile.TemporaryDirectory(dir=workdir) as d:
        osdi = pdk / "libs.tech/ngspice/osdi"
        Path(d, ".spiceinit").write_text(f"osdi {osdi}/psp103.osdi\nosdi {osdi}/r3_cmc.osdi\n")
        Path(d, "c.cir").write_text(text)
        env = dict(os.environ, OMP_NUM_THREADS="1")
        out = subprocess.run(["ngspice", "-b", "c.cir"], cwd=d, capture_output=True, text=True,
                             env=env).stdout
    vals = {}
    for k, v in re.findall(r"^(\w+)\s*=\s*([-+0-9.eE]+)", out, re.M):
        vals[k.lower()] = float(v)
    return vals, out


def run_case(pdk, workdir, pad, corner, r, c):
    rc = r * c
    t_rel = max(1e-6, 2e-9 * 50)
    t_asr = t_rel + max(12 * rc, 1e-6)
    t_end = t_asr + max(1e-6, 2 * rc)
    v, out = ngspice(pdk, netlist(pdk, pad, corner, r, c, t_rel, t_asr, t_end), workdir)
    need = ["vol", "tr", "tf", "r30", "r70", "f70", "f30", "tin", "vin"]
    if "vol" not in v or "r70" not in v:
        raise RuntimeError(f"measure failed {pad} {corner} {r} {c}:\n{out[-3000:]}")
    # a pad too weak to pull the bus below 30 % leaves the 30 % measures undefined (NaN)
    return dict(pad=pad, corner=corner, R=r, C=c, **{k: v.get(k, math.nan) for k in need})


def driver_checks(row, mode):
    """Bus timing our presets produce with these edges (SCL and SDA see the same R, C)."""
    period, sub, q, low, d, tc = PRESETS[mode]
    s = SPEC[mode]
    tlow, thigh, tset, tdel, tcond = low * q * CLK, (sub - low) * q * CLK, (low * q - d) * CLK, \
        d * CLK, tc * CLK
    r30, r70, f30, f70 = row["r30"], row["r70"], row["f30"], row["f70"]
    m = {
        # SCL low, 30 %..30 %: from assert (+f30) to release (+r30)
        "tLOW": tlow - f30 + r30 - s["tlow"],
        # SCL high, 70 %..70 %
        "tHIGH": thigh - r70 + f70 - s["thigh"],
        # SDA rising reaches 70 % before SCL reaches 30 % (worst case: SDA rising)
        "tSU;DAT": tset - r70 + r30 - s["tsudat"],
        # SCL falling 30 % -> SDA rising 70 % must be <= tVD;DAT max
        "tVD;DAT": s["tvd"] - (tdel - f30 + r70),
        # STOP: SCL rising 70 % -> SDA rising 30 %
        "tSU;STO": tcond - r70 + r30 - s["tsusto"],
        # tBUF and tSU;STA (spec 4.7 / 1.3 and 4.7 / 0.6 us): tc from a rise (70 %) to a fall
        "tBUF/tSU;STA": tcond - r70 + f30 - s["tbuf"],
        # our SDA sample (at d + P/2 - S after SCL falls) must come after SCL has risen to
        # 70 %, after a target's data is valid (tVD;DAT max), and before SCL falls again
        "SDA sample": min(tdel + period * CLK / 2 - SYNC - (tlow + r70),
                          tdel + period * CLK / 2 - SYNC - s["tvd"],
                          period * CLK - (tdel + period * CLK / 2)),
        # i2c_stop() reads the bus back tc after releasing SDA: the core must see it high
        "STOP readback": tcond - SYNC - row["tin"],
        # our own SCL readback samples mid sub-bit: the core input must see SCL high by then
        "readback": q * CLK / 2 - SYNC - row["tin"],
    }
    return {k: (-1.0 if math.isnan(x) else x) for k, x in m.items()}  # undefined = fail


def electrical(row, mode):
    vio = CORNERS[row["corner"]][3]
    s = SPEC[mode]
    fails = []
    if row["vol"] > 0.3 * vio:
        fails.append("VOL>VIL")      # the low level is not even a valid logic 0
    if row["tr"] > s["tr"]:
        fails.append("tr")
    if row["tf"] > s["tf"]:
        fails.append("tf")
    if mode == "400k" and row["tf"] < 20e-9 * vio / 5.5:
        fails.append("tf<min")
    if row["vol"] > VOL_MAX:
        fails.append("VOL")
    return fails


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--jobs", type=int, default=0)
    ap.add_argument("--out", default=str(HERE / "results"))
    a = ap.parse_args()
    pdk = pdk_dir()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    work = out / "tmp"
    work.mkdir(exist_ok=True)
    pads, corners, res, caps = (["4mA"], ["tt"], [2200], [100e-12]) if a.quick else \
        (PADS, list(CORNERS), RES, CAPS)
    jobs = a.jobs or int(subprocess.run([str(REPO / "scripts/jobs.sh"), "300"],
                                        capture_output=True, text=True).stdout.strip() or 4)
    cases = list(itertools.product(pads, corners, res, caps))
    print(f"PDK {pdk}\n{len(cases)} transient cases on {jobs} jobs", flush=True)

    vol3 = {}
    for pad, corner in itertools.product(pads, corners):
        v, o = ngspice(pdk, vol_netlist(pdk, pad, corner), work)
        m = re.search(r"v\(pad\)\s*=\s*([-+0-9.eE]+)", o)
        vol3[(pad, corner)] = float(m.group(1))
        print(f"VOL @3 mA {pad:5} {corner}: {vol3[(pad, corner)]:.3f} V", flush=True)

    rows = []
    with ThreadPoolExecutor(jobs) as ex:
        for row in ex.map(lambda k: run_case(pdk, work, *k), cases):
            rows.append(row)
            print(f"{row['pad']:5} {row['corner']} R={row['R']:5} C={row['C'] * 1e12:3.0f}p "
                  f"tr={row['tr'] * 1e9:7.1f} tf={row['tf'] * 1e9:6.1f} ns "
                  f"VOL={row['vol']:.3f} V tin={row['tin'] * 1e9:6.1f} ns vin={row['vin']:.2f} V",
                  flush=True)
    try:
        work.rmdir()
    except OSError:
        pass

    with open(out / "results.csv", "w", newline="") as f:
        w = csv.writer(f)
        hdr = ["pad", "corner", "R", "C_pF", "tr_ns", "tf_ns", "vol_bus_V", "rise30_ns",
               "rise70_ns", "fall70_ns", "fall30_ns", "tin_ns", "vin_V"]
        for mode in PRESETS:
            hdr += [f"{mode}_elec_fail", f"{mode}_drv_worst", f"{mode}_drv_margin_ns"]
        w.writerow(hdr)
        for r in rows:
            line = [r["pad"], r["corner"], r["R"], round(r["C"] * 1e12), *(
                round(r[k] * 1e9, 1) for k in ("tr", "tf")), round(r["vol"], 3), *(
                round(r[k] * 1e9, 1) for k in ("r30", "r70", "f70", "f30", "tin")),
                round(r["vin"], 3)]
            for mode in PRESETS:
                dm = driver_checks(r, mode)
                k = min(dm, key=dm.get)
                line += ["+".join(electrical(r, mode)) or "-", k, round(dm[k] * 1e9, 1)]
            w.writerow(line)

    # Summary tables: worst case over corners (and over pads where given).
    md = ["# I2C analog check: results\n", "Generated by `python3 verif/analog/run.py`.\n",
          "## VOL at 3 mA sink (spec <= 0.4 V)\n", "| pad | " + " | ".join(corners) + " |",
          "|---|" + "---|" * len(corners)]
    for pad in pads:
        md.append(f"| {pad} | " + " | ".join(
            ("cannot sink 3 mA FAIL" if vol3[(pad, c)] > CORNERS[c][3] else
             f"{vol3[(pad, c)]:.3f} V" + ("" if vol3[(pad, c)] <= VOL_MAX else " FAIL"))
            for c in corners) + " |")

    def cell(sel, mode):
        sub = [r for r in rows if sel(r)]
        trs = [r["tr"] for r in sub]
        trtxt = "tr n/a (low > 30 %)" if any(map(math.isnan, trs)) else f"{max(trs) * 1e9:.0f} ns"
        el = sorted({f for r in sub for f in electrical(r, mode)})
        dm = {}
        for r in sub:
            for k, v in driver_checks(r, mode).items():
                dm[k] = min(dm.get(k, 1), v)
        dfail = sorted(k for k, v in dm.items() if v < 0)
        bus = "ok" if not el else "FAIL " + ",".join(el)
        drv = "ok" if not dfail else "FAIL " + ",".join(dfail)
        return f"{trtxt}; bus {bus}; driver {drv}"

    for pad in pads:
        for mode in PRESETS:
            md += [f"\n## {mode}, {pad} pad: worst tr (30-70 %) over {'/'.join(corners)}, verdict\n",
                   "| R \\ C | " + " | ".join(f"{c * 1e12:.0f} pF" for c in caps) + " |",
                   "|---|" + "---|" * len(caps)]
            for rr in res:
                md.append(f"| {rr / 1000:g}k | " + " | ".join(
                    cell(lambda r: r["pad"] == pad and r["R"] == rr and r["C"] == cc, mode)
                    for cc in caps) + " |")
    md.append("\nFAIL codes: tr/tf/tf<min/VOL = bus electrical spec (VOL at the bus's own "
              "pull-up current); VOL>VIL = the low level stays above 0.3 VDD; "
              "tLOW/tHIGH/tSU;DAT/tVD;DAT/tSU;STO/tBUF/tSU;STA = timing our presets "
              "produce with these edges; SDA sample = our SDA sample point not after SCL "
              "70 % and tVD;DAT max; STOP readback = i2c_stop() reads the bus before it "
              "rose; readback = SCL not yet seen high by the core when our "
              "SCL port samples it (falsely reported as clock stretching).")
    # RC budget of each driver check: largest R*C (over all pads/corners) at which it still
    # passes, and smallest at which it fails.
    md.append("\n## Driver RC budget (R*C, all pads and corners whose bus VOL <= 0.4 V)\n")
    md.append("| mode | check | largest R*C passing | smallest R*C failing |")
    md.append("|---|---|---|---|")
    for mode in PRESETS:
        for k in driver_checks(rows[0], mode):
            valid = [r for r in rows if r["vol"] <= VOL_MAX]
            ok = [r["R"] * r["C"] for r in valid if driver_checks(r, mode)[k] >= 0]
            bad = [r["R"] * r["C"] for r in valid if driver_checks(r, mode)[k] < 0]
            f = lambda xs, fn: f"{fn(xs) * 1e9:.0f} ns" if xs else "-"
            md.append(f"| {mode} | {k} | {f(ok, max)} | {f(bad, min)} |")
    md.append("\nfall time tf (70-30 %), ns, range over corners:\n")
    md.append("| pad | R \\ C | " + " | ".join(f"{c * 1e12:.0f} pF" for c in caps) + " |")
    md.append("|---|---|" + "---|" * len(caps))
    for pad in pads:
        for rr in res:
            cs = []
            for cc in caps:
                tfs = [r["tf"] * 1e9 for r in rows if r["pad"] == pad and r["R"] == rr
                       and r["C"] == cc]
                ok = [t for t in tfs if not math.isnan(t)]
                cs.append((f"{min(ok):.1f}-{max(ok):.1f}" if ok else "-")
                          + (" (n/a in a corner)" if len(ok) < len(tfs) else ""))
            md.append(f"| {pad} | {rr / 1000:g}k | " + " | ".join(cs) + " |")
    (out / "summary.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    main()
