"""Helpers for sigrok decoders that need real time (WS2812, 1-Wire).

The benches run the chip clock at CLK_NS = 10 ns, but the C programs time everything for the
real 60 MHz clock. sigrok's WS281x and 1-Wire decoders judge pulse widths in seconds, so the
recording is written with chip cycles converted to 60 MHz time, on a 10 ns grid
(1 cycle = 16.67 ns; rounding error <= 5 ns, far below the protocols' tolerances).
"""
import re
import subprocess

from sigrok_decode import DecodeError, find_sigrok_cli

F_CLK = 60e6
UNIT_NS = 10


def write_vcd(path, changes, name, end_cycle, f_clk=F_CLK):
    """changes: [(cycle, level)] of one signal; written in 10 ns units of real time."""
    def t(c):
        return int(round(c * 1e9 / f_clk / UNIT_NS))
    t0 = changes[0][0]
    with open(path, "w") as f:
        f.write(f"$timescale {UNIT_NS} ns $end\n$scope module top $end\n"
                f"$var wire 1 ! {name} $end\n$upscope $end\n$enddefinitions $end\n")
        last = None
        for c, v in changes:
            tt = t(c - t0)
            if last is not None and tt == last:
                f.write(f"{int(v)}!\n")
                continue
            f.write(f"#{tt}\n{int(v)}!\n")
            last = tt
        f.write(f"#{t(end_cycle - t0)}\n")
    return path


_ANN = re.compile(r"^(\d+)-(\d+) (\S+): (.*)$")


def sigrok(vcd, stack, annotation):
    """Run a decoder stack (e.g. "onewire_link:owr=ow,onewire_network") and return
    [(start_sample, text)] of one annotation class ("decoder=class")."""
    exe = find_sigrok_cli()
    if not exe:
        raise DecodeError("sigrok-cli not found")
    cmd = [exe, "-I", "vcd:skip=0", "-i", str(vcd), "-P", stack, "-A", annotation,
           "--protocol-decoder-samplenum"]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    errs = [ln for ln in p.stderr.splitlines()
            if ln.strip() and "tenma" not in ln and "SyntaxError: invalid syntax" not in ln
            and "Inexact rounding of samplerate" not in ln]
    if p.returncode != 0 or errs:
        raise DecodeError(f"sigrok-cli failed ({p.returncode}): {' '.join(cmd)}\n"
                          + "\n".join(errs))
    out = []
    for ln in p.stdout.splitlines():
        m = _ANN.match(ln)
        if not m:
            raise DecodeError(f"unexpected sigrok output line: {ln!r}")
        out.append((int(m.group(1)), m.group(4)))
    return out
