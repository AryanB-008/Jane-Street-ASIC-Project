#!/usr/bin/env python3
"""Add the timing-closure variants to an explore-routing variants.json and make them active.

usage: explore_variants.py <variants.json> <round-tag> <name> [<name> ...]
Names: <F|L>_<opts joined by '_'>, opts from OPTS below (F = flop RF base F_a20, L = latch
L_a20). Example: F_all F_all_td L_all.
"""
import json, copy, sys

RC = {"*": {"Metal1": {"res": 2.11e-3, "cap": 1.9e-4}, "Metal2": {"res": 1.29e-3, "cap": 1.9e-4},
            "Metal3": {"res": 1.29e-3, "cap": 1.9e-4}, "Metal4": {"res": 1.29e-3, "cap": 1.9e-4},
            "TopMetal1": {"res": 3.2e-5, "cap": 2.2e-4}}}
GRT = {"RUN_POST_GRT_DESIGN_REPAIR": True, "RUN_POST_GRT_RESIZER_TIMING": True}
TR = {"MAX_TRANSITION_CONSTRAINT": 1.0}
OPTS = {
    "rc": {"LAYERS_RC": RC},
    "grt": GRT,
    "tr": TR,
    "tr75": {"MAX_TRANSITION_CONSTRAINT": 0.75},
    "all": {"LAYERS_RC": RC, **GRT, **TR},
    "td": {"PL_TIMING_DRIVEN": True},
    "d1": {"SYNTH_STRATEGY": "DELAY 1"},
    "d0": {"SYNTH_STRATEGY": "DELAY 0"},
    "a0": {"SYNTH_STRATEGY": "AREA 0"},
    "m3": {"PL_RESIZER_SETUP_SLACK_MARGIN": 0.3, "GRT_RESIZER_SETUP_SLACK_MARGIN": 0.3},
    "dn66": {"PL_TARGET_DENSITY_PCT": 66},
    "dn54": {"PL_TARGET_DENSITY_PCT": 54},
    "fo6": {"MAX_FANOUT_CONSTRAINT": 6},
    "csa": {"SYNTH_ADDER_TYPE": "CSA"},
}
DOC = ("rc = LAYERS_RC calibrated to the OpenRCX SPEF (0.19 fF/um on Metal1-4, ~2.5x LEF wire R; "
       "the tech-LEF estimate used before routing is 0.07-0.09 fF/um, so pre-route repair saw about half "
       "the wire load); tr = MAX_TRANSITION_CONSTRAINT 1.0 ns (slow lib allows 2.5 ns and 0.3 pF on "
       "buf_1); grt = RUN_POST_GRT_DESIGN_REPAIR + RUN_POST_GRT_RESIZER_TIMING; all = rc+tr+grt; "
       "td = PL_TIMING_DRIVEN; d1/d0/a0 = SYNTH_STRATEGY; m3 = setup slack margin 0.3; dnNN = density; "
       "fo6 = max fanout 6; csa = SYNTH_ADDER_TYPE CSA; ps = RTL overlay src_pinsel (registered one-hot in-pin selects, cycle-exact).")

path, tag, *names = sys.argv[1:]
d = json.load(open(path))
V = d["variants"]
for n in names:
    base, *opts = n.split("_")
    v = copy.deepcopy(V[{"F": "F_a20", "L": "L_a20"}[base]])
    for o in opts:
        if o == "ps":   # in-pin select restructure (RTL overlay, see docs/timing-closure.md)
            v["src_overlay"] = "scripts/pe/explore/src_pinsel"
        else:
            v["set"].update(OPTS[o])
    V[n] = v
d["active"] = names
d["//" + tag] = DOC
json.dump(d, open(path, "w"), indent=1)
print(names)
