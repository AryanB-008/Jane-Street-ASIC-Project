#!/usr/bin/env python3
"""Name the nets on SRAM macro pins, for scripts/eqy.sh.

EQY compares every input pin of a black-box macro, so the net on each pin is a cut point. The
netlist computes A_REN from the A_WEN net (A_REN = en & ~A_WEN, which equals the RTL's en & ~we),
so with A_WEN cut free the A_REN partition fails. EQY's `amend` rule (put the logic that drives a
cut net into the partitions that read it) needs a matched NAME, and these nets have none in the
RTL ($and cells) or the netlist (_00018_). This script prints yosys `rename` commands that give
the net on <pins> of every RM_IHPSG13_* cell the name <cell>.<pin> (same on both sides, since the
macro instance names match), when the net has no real name yet.

  eqy_srampins.py <yosys write_json> <pin,pin,...>
"""
import json
import re
import sys

UNNAMED = re.compile(r"^(\$.*|_\d+_)$")     # private (RTL) or generated (netlist) names


def main():
    design = json.load(open(sys.argv[1]))
    pins = sys.argv[2].split(",")
    mods = design["modules"]
    top = next(n for n, m in mods.items() if m.get("attributes", {}).get("top"))
    m = mods[top]
    names = {}
    for n, net in m["netnames"].items():
        if len(net["bits"]) == 1:
            names.setdefault(net["bits"][0], []).append(n)
    out = []
    for cn, c in sorted(m["cells"].items()):
        if not c["type"].startswith("RM_IHPSG13_"):
            continue
        for p in pins:
            bits = c["connections"].get(p, [])
            if len(bits) != 1 or not isinstance(bits[0], int):
                continue
            ns = names.get(bits[0], [])
            if not ns or any(not UNNAMED.match(n) for n in ns):
                continue                         # already has a real name (or none to rename)
            out.append(f"rename {sorted(ns)[0]} {cn}.{p}")
    if out:                                      # rename works inside the active module only
        print("\n".join([f"cd {top}"] + out + ["cd .."]))


if __name__ == "__main__":
    main()
