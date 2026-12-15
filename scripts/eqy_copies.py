#!/usr/bin/env python3
"""Merge the unnamed register copies that synthesis makes, for scripts/eqy.sh.

Yosys' memory_dff pass (part of synth) merges the register that drives a register-array read
address into the read port; memory_map then rebuilds that address register as new flops whose
inputs are the original register's inputs. The netlist therefore has an unnamed copy (_00000_)
next to the named original (u_top.mmio_addr[2]), and both load the same value at every clock
edge. EQY cannot match the unnamed copy (a gold net can be matched to one gate net only), so the
copy stays inside the partitions that read it with a free start value, and induction fails
(start_pc, sh_tx partitions).

This script finds each copy: an unnamed flop U and a named flop N of the same cell type whose
input pins (all but the clock) are driven by logic with the same support (the same flops, ports
and macro outputs). For each pair it writes
  - <proof.v>: the netlist plus, per input pin, `assign eqy_cp<i>_<pin>_u/_n` = U's and N's pin
    nets. eqy.sh proves each pair equal with `sat -prove` on combinational logic where every flop
    output is a free variable: U and N then load the same value at every clock edge from ANY
    state, so U == N after the first clock edge (the chip holds rst_n low for many cycles).
  - <merged.v>: the netlist with U removed and its output net driven by N (`assign U = N`). EQY
    checks this netlist against the RTL. The proof above makes the two netlists equal after the
    first clock edge, so nothing that EQY proves is lost.
A wrong candidate fails the sat proof (eqy.sh stops), it cannot hide a difference.

  eqy_copies.py <yosys write_json of the netlist> <liberty> <netlist.v> <proof.v> <merged.v>
Output (stdout): the `sat -prove` command for <proof.v> (empty: no copies); notes on stderr.
"""
import json
import re
import sys

UNNAMED = re.compile(r"^_\d+_$")       # yosys' auto names in a written netlist
SIMPLE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")


def vname(n):
    """A net or cell name as written in Verilog."""
    return n if SIMPLE.match(n) else f"\\{n} "


def sequential_cells(lib_path):
    """Liberty cells that hold state (ff or latch groups)."""
    seq, cell = set(), None
    with open(lib_path) as f:
        for line in f:
            m = re.match(r"\s*cell\s*\(\s*\"?([\w$]+)\"?\s*\)", line)
            if m:
                cell = m.group(1)
            elif cell and re.match(r"\s*(ff|latch|ff_bank|latch_bank)\s*\(", line):
                seq.add(cell)
    return seq


def find_copies(design, seq_types):
    mods = design["modules"]
    top = next(n for n, m in mods.items() if m.get("attributes", {}).get("top"))
    m = mods[top]

    def directions(cell):
        d = cell.get("port_directions")
        if d:
            return d
        return {p: v["direction"] for p, v in mods[cell["type"]]["ports"].items()}

    names = {}                                  # bit -> names
    for n, net in m["netnames"].items():
        if n.startswith("$"):
            continue
        for b in net["bits"]:
            names.setdefault(b, []).append(n)

    driver = {}                                 # bit -> combinational cell
    state = set()                               # cone leaves: flop/macro outputs, inputs
    for p in m["ports"].values():
        if p["direction"] == "input":
            state.update(b for b in p["bits"] if isinstance(b, int))
    flops = {}
    for cn, c in m["cells"].items():
        dirs = directions(c)
        leaf = c["type"] in seq_types or c["type"].startswith("RM_")
        for p, bits in c["connections"].items():
            if dirs.get(p) == "output":
                for b in bits:
                    if isinstance(b, int):
                        if leaf:
                            state.add(b)
                        else:
                            driver[b] = cn
        if c["type"] in seq_types:
            flops[cn] = c

    memo = {}

    def support(bit):
        if not isinstance(bit, int):
            return frozenset()
        if bit in state:
            return frozenset([bit])
        if bit in memo:
            return memo[bit]
        stack, seen, sup = [bit], {bit}, set()
        while stack:
            b = stack.pop()
            if b in state:
                sup.add(b)
                continue
            if b in memo:
                sup |= memo[b]
                continue
            cn = driver.get(b)
            if cn is None:
                continue                         # undriven or constant
            c = m["cells"][cn]
            dirs = directions(c)
            for p, bits in c["connections"].items():
                if dirs.get(p) == "input":
                    for x in bits:
                        if isinstance(x, int) and x not in seen:
                            seen.add(x)
                            stack.append(x)
        memo[bit] = frozenset(sup)
        return memo[bit]

    def data_pins(c):
        dirs = directions(c)
        return sorted(p for p in c["connections"]
                      if dirs.get(p) == "input" and p not in ("CLK", "GATE", "GATE_N"))

    def signature(c):
        # cell function, not drive strength: the resizer may size a copy and its original apart
        return (re.sub(r"_\d+$", "", c["type"]), tuple((p, frozenset().union(*(support(b) for b in c["connections"][p])))
                                 for p in data_pins(c)))

    def qbit(c):
        dirs = directions(c)
        outs = [b for p, bits in c["connections"].items() if dirs.get(p) == "output" for b in bits]
        return outs[0] if len(outs) == 1 else None

    def public(bit):
        return sorted(n for n in names.get(bit, []) if not UNNAMED.match(n))

    def netname(bit):
        """A name for a 1-bit net (a constant as a Verilog literal)."""
        if not isinstance(bit, int):
            return {"0": "1'b0", "1": "1'b1"}.get(bit, "1'bx")
        ns = names.get(bit, [])
        one = [n for n in ns if len(m["netnames"][n]["bits"]) == 1]
        if one:
            return vname(sorted(one)[0])
        n = sorted(ns)[0]
        return f"{vname(n)}[{m['netnames'][n]['bits'].index(bit) + m['netnames'][n].get('offset', 0)}]"

    unnamed, by_sig = [], {}
    for cn, c in flops.items():
        q = qbit(c)
        if q is None:
            continue
        if public(q):
            by_sig.setdefault(signature(c), []).append(cn)
        elif names.get(q):
            unnamed.append(cn)

    pairs = []
    for cu in sorted(unnamed, key=lambda cn: names[qbit(flops[cn])][0]):
        u = flops[cu]
        cands = by_sig.get(signature(u), [])
        uq = names[qbit(u)][0]
        if len(cands) != 1:
            print(f"eqy_copies: {uq}: {len(cands)} candidates, left as is", file=sys.stderr)
            continue
        n = flops[cands[0]]
        nq = public(qbit(n))[0]
        pins = [(p, netname(u["connections"][p][0]), netname(n["connections"][p][0]))
                for p in data_pins(u)]
        pairs.append((cu, uq, nq, pins))
        print(f"eqy_copies: {uq} (cell {cu}) is a copy of {nq}", file=sys.stderr)
    return pairs


def main():
    js, lib, nl, proof_v, merged_v = sys.argv[1:6]
    pairs = find_copies(json.load(open(js)), sequential_cells(lib))
    text = open(nl).read()
    end = text.rindex("endmodule")

    extra, props = [], []
    for i, (cu, uq, nq, pins) in enumerate(pairs):
        for p, un, nn in pins:
            extra += [f"  wire eqy_cp{i}_{p}_u, eqy_cp{i}_{p}_n;",
                      f"  assign eqy_cp{i}_{p}_u = {un};", f"  assign eqy_cp{i}_{p}_n = {nn};"]
            props.append(f"-prove eqy_cp{i}_{p}_u eqy_cp{i}_{p}_n")
    if props:                                   # one SAT call proves all pin pairs together
        print("sat -set-def-inputs -verify " + " ".join(props))
    open(proof_v, "w").write(text[:end] + "\n".join(extra) + "\n" + text[end:])

    merged = text
    for cu, uq, nq, pins in pairs:
        # any write_verilog layout (Yosys: pins one per line; OpenROAD: first pin on the header
        # line, one-space indent): from "<type> <name> (" to the first ");"
        inst = re.compile(r"^[ \t]*\S+[ \t]+" + re.escape(vname(cu)) + r"[ \t]*\([\s\S]*?\);[ \t]*\n", re.M)
        merged, k = inst.subn("", merged, count=1)
        if k != 1:
            sys.exit(f"eqy_copies: cell {cu} not found in {nl}")
        end = merged.rindex("endmodule")
        merged = merged[:end] + f"  assign {vname(uq)} = {vname(nq)};\n" + merged[end:]
    open(merged_v, "w").write(merged)


if __name__ == "__main__":
    main()
