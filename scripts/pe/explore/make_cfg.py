#!/usr/bin/env python3
"""Write src/cfg_<variant>.json = base_config.json + variant (variants.json) + TT user config,
i.e. what tt_tool --harden feeds LibreLane, for local partial flows (scripts/pe/dpl-style:
python -m librelane ... src/cfg_<variant>.json). usage: make_cfg.py <variant> [user_config.json]"""
import json
import sys

def place(cfg, v):
    """'macros': {"imem": [x, y, "FS"], "dmem": [x, y, "FS"]} moves the SRAMs."""
    for key, (x, y, o) in v.get("macros", {}).items():
        for m in cfg["MACROS"].values():
            for inst, p in m["instances"].items():
                if f"u_{key}." in inst:
                    p["location"] = [x, y]
                    p["orientation"] = o


name = sys.argv[1]
uc = sys.argv[2] if len(sys.argv) > 2 else "/home/aryan/Downloads/jane-street-asic/protocol-emulator/src/user_config.json"
v = json.load(open("scripts/pe/explore/variants.json"))["variants"][name]
cfg = {k: x for k, x in json.load(open("scripts/pe/explore/base_config.json")).items() if k != "//"}
for k in v.get("del", []):
    cfg.pop(k, None)
cfg.update(v.get("set", {}))
place(cfg, v)
cfg.update(json.load(open(uc)))
cfg.pop("DRT_SAVE_DRC_REPORT_ITERS", None)
json.dump(cfg, open(f"src/cfg_{name}.json", "w"), indent=1)
print(f"src/cfg_{name}.json")
