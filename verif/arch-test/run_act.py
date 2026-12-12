#!/usr/bin/env python3
"""Run the RISC-V architectural tests (riscv-arch-test, ACT4) on Metronome.

ACT4 makes self-checking tests in two passes, and this script follows it:
  1. signature ELF (-DSIGNATURE, reference-model macros) -> reference model -> signature
     (one 32-bit word per line, begin_signature..end_signature)
  2. the framework's own sig_modify.process_signature_file() turns it into assembler data,
     and the self-checking ELF (-DRVTEST_SELFCHECK) is built with the expected values inside:
     every RVTEST_SIGUPD compares its result with the reference and jumps to the failure
     report on a mismatch; the end of the test also checks the number of signature updates.
The suite uses the Sail model as reference. Sail is not installed here, so the reference is
QEMU (qemu-system-riscv32 -M none -cpu rv32e, an independent RISC-V model), running the same
signature ELF at the same addresses (auipc/jal results depend on them).

Each test then runs on two Metronome models, each in two ways:
  iss  model/metronome/iss.py (Python ISS), rtl  src/ mt_core + mt_periph (tb_arch.v, Icarus)
  sig   the signature ELF; its signature region must equal the reference word for word
  self  the self-checking ELF; it must reach RVMODEL_HALT_PASS (mt_halt_code = 1)
A test passes when all four agree with the reference.

Usage: run_act.py [-j JOBS] [--suite E] [--only add,sub] [--targets iss,rtl]
Environment: ACT_DIR (default tools/riscv-arch-test); ACT_RTL_SRC (default src/; point it at a
mutated copy to check that a broken core fails). Output in verif/arch-test/build/.
"""
import argparse
import importlib.util
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO / "model"))
from metronome.elf import load_elf, symbol, write_hex  # noqa: E402
from metronome.iss import Machine, RUNNING, DMEM_BASE  # noqa: E402

ACT = Path(os.environ.get("ACT_DIR", REPO / "tools" / "riscv-arch-test"))
BUILD = HERE / "build"
IAW, DAW = 16, 14                   # 256 KB IMEM, 64 KB DMEM (link.ld, tb_arch.v)
IWORDS, DWORDS = 1 << IAW, 1 << DAW
MAX_CYCLES = 5_000_000
CONSOLE = 0x2000_0F00
CC = "riscv-none-elf-gcc"
SAIL_DEFS = ["-DSAIL_CLINT_BASE_ADDRESS=0x20008000",          # unused by the RV32E tests
             "-DSAIL_SIMPLE_INTERRUPT_GENERATOR_BASE_ADDRESS=0x2000C000", "-DSAIL_HARTID=0"]
# Extensions in the RV32E suite. Metronome implements only the base ISA (E).
IMPLEMENTED = {"E"}


def _sig_modify():
    spec = importlib.util.spec_from_file_location(
        "act_sig_modify", ACT / "framework" / "src" / "act" / "sig_modify.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def compile_elf(src, out, extra):
    march = re.search(r"^# MARCH: (\S+)", src.read_text(), re.M)   # from the test's header
    cmd = [CC, "-Wl,--no-warn-rwx-segments", f"-I{HERE}", f"-T{HERE / 'link.ld'}", "-O0", "-g",
           "-mcmodel=medany", "-nostdlib", f"-I{ACT / 'tests' / 'env'}",
           "-Wl,--defsym=__stack_size=128",
           f"-march={march.group(1) if march else 'rv32e_zicsr_zifencei'}", "-mabi=ilp32e",
           "-DTEST_FLEN=32", f'-DTEST_FILE="{src.name}"', *extra, "-o", str(out), str(src)]
    subprocess.run(cmd, check=True, capture_output=True, text=True)


# ---------------------------------------------------------------- reference model (QEMU)
class Qmp:
    def __init__(self, path):
        self.s = socket.socket(socket.AF_UNIX)
        for _ in range(200):
            try:
                self.s.connect(path)
                break
            except OSError:
                time.sleep(0.02)
        self.f = self.s.makefile("rw")
        self._read()                      # greeting
        self.cmd("qmp_capabilities")

    def _read(self):
        while True:
            msg = json.loads(self.f.readline())
            if "event" not in msg:
                return msg

    def cmd(self, name, **args):
        self.f.write(json.dumps({"execute": name, "arguments": args}) + "\n")
        self.f.flush()
        r = self._read()
        if "error" in r:
            raise RuntimeError(r["error"])
        return r["return"]

    def hmp(self, line):
        return self.cmd("human-monitor-command", **{"command-line": line})


def qemu_signature(elf, timeout=60):
    """Run the signature ELF on QEMU until it stores to tohost; return (tohost, words)."""
    begin, end, tohost = (symbol(elf, s) for s in ("begin_signature", "end_signature", "tohost"))
    with tempfile.TemporaryDirectory() as td:
        sock, dump = os.path.join(td, "qmp"), os.path.join(td, "sig.bin")
        p = subprocess.Popen(
            ["qemu-system-riscv32", "-M", "none", "-cpu", "rv32e", "-m", "320M",
             "-display", "none", "-serial", "none", "-monitor", "none", "-nodefaults",
             "-qmp", f"unix:{sock},server=on,wait=off",
             "-device", f"loader,file={elf},cpu-num=0"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            q = Qmp(sock)
            t0 = time.time()
            while True:                   # tohost = 1 (pass) or 3 (fail), tohost+4 = 0
                w = q.hmp(f"xp /2wx {tohost:#x}").split()
                v, hi = int(w[-2], 16), int(w[-1], 16)
                if v in (1, 3) and hi == 0:
                    break
                if time.time() - t0 > timeout:
                    raise TimeoutError(f"QEMU: no tohost store after {timeout} s")
                time.sleep(0.02)
            q.cmd("stop")
            q.cmd("pmemsave", val=begin, size=end - begin, filename=dump)
            data = open(dump, "rb").read()
            q.cmd("quit")
        finally:
            p.kill()
            p.wait()
    return v, [int.from_bytes(data[i:i + 4], "little") for i in range(0, len(data), 4)]


# ---------------------------------------------------------------- Metronome: ISS
class ActMachine(Machine):
    def __init__(self, tohost=None):
        super().__init__(imem_words=IWORDS, dmem_words=DWORDS)
        self.console = []
        self.tohost = tohost

    def _write_word(self, a, data, mask):
        if a == self.tohost and data > 3:            # HTIF putchar (signature ELFs)
            self.console.append(chr(data & 0xFF))
        super()._write_word(a, data, mask)

    def _mmio_write(self, a, data, bitmask):
        if a == CONSOLE:
            self.console.append(chr(data & 0xFF))
            return
        super()._mmio_write(a, data, bitmask)


def run_iss(elf, tohost=None):
    """Returns (thread 0 status, DMEM words, console text, stop reason)."""
    im, dm, entry = load_elf(elf, IWORDS, DWORDS)
    m = ActMachine(tohost)
    m.load_imem(im)
    m.load_dmem(dm)
    m.start_pc = [entry, 0, 0, 0]
    m.enable(1)
    th = None if tohost is None else (tohost - DMEM_BASE) // 4
    stop = "timeout"
    for c in range(MAX_CYCLES):
        m.step()
        if m.status[0] != RUNNING and m._inflight[0] is None:
            stop = "halt"
            break
        if th is not None and (c & 63) == 0 and m.dmem[th] in (1, 3) and m.dmem[th + 1] == 0:
            stop = "tohost"
            break
    return m.status[0], m.dmem, "".join(m.console), stop


# ---------------------------------------------------------------- Metronome: RTL
SRC = ["mt_core.v", "mt_decode.v", "mt_alu.v", "mt_regfile.v", "mt_periph.v", "mt_mmio.v",
       "mt_ports.v", "mt_port.v", "mt_pinmux.v", "mt_crc.v"]


def build_rtl():
    src = Path(os.environ.get("ACT_RTL_SRC", REPO / "src"))   # another dir: mutation checks
    out = BUILD / "tb_arch.vvp"
    subprocess.run(["iverilog", "-g2012", "-DSIM", f"-I{src}", "-o", str(out),
                    str(HERE / "tb_arch.v"), *[str(src / s) for s in SRC]], check=True)
    return out


def run_rtl(elf, tohost=None):
    im, dm, _ = load_elf(elf, IWORDS, DWORDS)
    base = Path(str(elf) + ".rtl")
    write_hex(im, f"{base}.imem.hex")
    write_hex(dm, f"{base}.dmem.hex")
    args = ["vvp", "-n", str(BUILD / "tb_arch.vvp"), f"+IMEM={base}.imem.hex",
            f"+DMEM={base}.dmem.hex", f"+OUT={base}.out.hex", f"+MAX_CYCLES={MAX_CYCLES}"]
    if tohost is not None:
        args.append(f"+TOHOST={(tohost - DMEM_BASE) // 4}")
    r = subprocess.run(args, capture_output=True, text=True, check=True)
    m = re.search(r"RESULT status=(\d+) pc=(\w+) cycles=(\d+) stop=(\w+)", r.stdout)
    if not m:
        raise RuntimeError("tb_arch: no RESULT line\n" + r.stdout[-2000:] + r.stderr[-2000:])
    console = r.stdout[:m.start()]
    words = [int(w, 16) for w in Path(f"{base}.out.hex").read_text().splitlines()
             if w.strip() and not w.startswith("//")]          # skip "// 0x..." address lines
    if len(words) != DWORDS:
        raise RuntimeError(f"tb_arch: DMEM dump has {len(words)} words")
    return int(m.group(1)), words, console, m.group(4)


# ---------------------------------------------------------------- one test
def run_test(src, targets):
    name = src.stem
    d = BUILD / src.parent.name
    d.mkdir(parents=True, exist_ok=True)
    sig_elf, sel_elf = d / f"{name}.sig.elf", d / f"{name}.elf"
    res = {"test": name}
    try:
        compile_elf(src, sig_elf, ["-DSIGNATURE", *SAIL_DEFS])
        code, ref = qemu_signature(sig_elf)
        if code != 1:
            raise RuntimeError(f"reference (QEMU) did not pass: tohost={code}")
        sig_file = d / f"{name}.sig"
        sig_file.write_text("".join(f"{w:08x}\n" for w in ref))
        _sig_modify().process_signature_file(sig_file, 32)
        compile_elf(src, sel_elf, ["-DRVTEST_SELFCHECK", "-DXLEN=32",
                                   f'-DSIGNATURE_FILE="{sig_file.with_suffix(".results")}"'])
    except Exception as e:  # noqa: BLE001
        res["error"] = f"build/reference: {e}"
        return res
    res["ref_words"] = len(ref)
    res["imem"] = _text_end(sel_elf)
    lo = (symbol(sig_elf, "begin_signature") - DMEM_BASE) // 4
    halt = (symbol(sel_elf, "mt_halt_code") - DMEM_BASE) // 4
    tohost = symbol(sig_elf, "tohost")
    for t in targets:
        run = run_iss if t == "iss" else run_rtl
        try:
            st, dmem, con, stop = run(sig_elf, tohost)
            got = dmem[lo:lo + len(ref)]
            bad = [i for i in range(len(ref)) if got[i] != ref[i]]
            res[f"{t}_sig"] = "PASS" if stop == "tohost" and dmem[(tohost - DMEM_BASE) // 4] == 1 \
                and not bad else "FAIL"
            res[f"{t}_console"] = con
            if res[f"{t}_sig"] == "FAIL":
                res[f"{t}_sig_detail"] = (
                    f"stop={stop} status={st} mismatching words={len(bad)}"
                    + "".join(f"\n      sig[{i}] got {got[i]:08x} want {ref[i]:08x}"
                              for i in bad[:8]))
            st, dmem, con, stop = run(sel_elf)
            ok = stop == "halt" and dmem[halt] == 1
            res[f"{t}_self"] = "PASS" if ok else "FAIL"
            if not ok:
                res[f"{t}_self_detail"] = (f"stop={stop} status={st} halt_code={dmem[halt]}"
                                           f"\n      console: {con.strip()[:600]}")
        except Exception as e:  # noqa: BLE001
            res[f"{t}_sig"] = res[f"{t}_self"] = "ERROR"
            res[f"{t}_self_detail"] = str(e)[:600]
    return res


def negative_control(src, targets):
    """The checking must be able to fail: rebuild one self-checking ELF with one expected
    signature word changed (the first test result after the canary) and require that no
    target passes. On Metronome a mismatch does not reach RVMODEL_HALT_FAIL: the ACT failure
    report reads the two .word pointers placed after the failing check's jal, i.e. it loads
    from IMEM, and the Harvard core stops the thread with an access fault (status 5) there.
    Returns {target: (ok, description)}."""
    d = BUILD / src.parent.name
    results = (d / f"{src.stem}.results").read_text().splitlines()
    k = [i for i, l in enumerate(results) if l.startswith(".word")][1]
    results[k] = f".word 0x{int(results[k].split()[1], 16) ^ 1:08x}"
    neg = d / f"{src.stem}.neg.results"
    neg.write_text("\n".join(results) + "\n")
    elf = d / f"{src.stem}.neg.elf"
    compile_elf(src, elf, ["-DRVTEST_SELFCHECK", "-DXLEN=32", f'-DSIGNATURE_FILE="{neg}"'])
    halt = (symbol(elf, "mt_halt_code") - DMEM_BASE) // 4
    out = {}
    for t in targets:
        st, dmem, con, stop = (run_iss if t == "iss" else run_rtl)(elf)
        ok = stop == "halt" and dmem[halt] != 1
        out[t] = (ok, f"stop={stop} status={st} halt_code={dmem[halt]} console={con.strip()[:200]!r}")
    return out


def _text_end(elf):
    out = subprocess.run(["riscv-none-elf-size", "-A", str(elf)], capture_output=True,
                         text=True, check=True).stdout
    return sum(int(l.split()[1]) for l in out.splitlines() if l.startswith(".text"))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("-j", "--jobs", type=int, default=1)
    ap.add_argument("--suite", default="E", help="comma list of rv32e suites (default E)")
    ap.add_argument("--only", default="", help="comma list of instruction names, e.g. add,jal")
    ap.add_argument("--targets", default="iss,rtl")
    a = ap.parse_args()
    if not (ACT / "tests" / "rv32e").is_dir():
        sys.exit(f"riscv-arch-test not found at {ACT} (clone it there, see README.md)")
    BUILD.mkdir(exist_ok=True)
    targets = [t for t in a.targets.split(",") if t]
    if "rtl" in targets:
        build_rtl()
    all_suites = sorted(p.name for p in (ACT / "tests" / "rv32e").iterdir() if p.is_dir())
    suites = a.suite.split(",")
    tests = []
    for s in suites:
        if s not in IMPLEMENTED:
            print(f"note: suite {s} is not implemented by Metronome; running it anyway")
        tests += sorted((ACT / "tests" / "rv32e" / s).glob("*.S"))
    if a.only:
        want = set(a.only.split(","))
        tests = [t for t in tests if t.stem.split("-")[1] in want]
    rev = subprocess.run(["git", "-C", str(ACT), "rev-parse", "--short", "HEAD"],
                         capture_output=True, text=True).stdout.strip()
    print(f"riscv-arch-test {rev}; suites run: {','.join(suites)}; not run: "
          f"{','.join(s for s in all_suites if s not in suites)} (Metronome implements only "
          f"{','.join(sorted(IMPLEMENTED))})")
    print(f"reference: QEMU (-cpu rv32e); targets: {','.join(targets)}; jobs: {a.jobs}")
    with ProcessPoolExecutor(max_workers=a.jobs) as ex:
        results = list(ex.map(run_test, tests, [targets] * len(tests)))
    cols = [f"{t}_{k}" for t in targets for k in ("sig", "self")]
    print(f"\n{'test':16s} {'IMEM B':>7s} {'sig words':>9s} " + " ".join(f"{c:>8s}" for c in cols))
    nfail = 0
    for r in results:
        if "error" in r:
            nfail += 1
            print(f"{r['test']:16s} ERROR {r['error'][:200]}")
            continue
        line = f"{r['test']:16s} {r['imem']:7d} {r['ref_words']:9d} " + \
            " ".join(f"{r.get(c, '-'):>8s}" for c in cols)
        print(line)
        for c in cols:
            if r.get(c) != "PASS":
                nfail += 1
                if f"{c}_detail" in r:
                    print(f"    {c}: {r[f'{c}_detail']}")
    n = len(results)
    print(f"\n{n} tests, {n * len(cols)} checks: "
          + ("all PASS" if nfail == 0 else f"{nfail} FAIL"))
    if tests and "error" not in results[0]:
        for t, (ok, con) in negative_control(tests[0], targets).items():
            print(f"negative control ({tests[0].stem}, one expected word changed) on {t}: "
                  + ("does not pass, as it must" if ok else "PASSED (checking is broken)")
                  + f"\n    {con}")
            nfail += not ok
    sys.exit(1 if nfail else 0)


if __name__ == "__main__":
    main()
