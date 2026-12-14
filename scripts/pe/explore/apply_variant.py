#!/usr/bin/env python3
"""Apply one chip-config variant (scripts/pe/explore/variants.json) to src/config.json.

A variant is {"set": {KEY: value, ...}, "del": [KEY, ...], "patch": "path/to.patch" (optional),
"drt_stall": {...} (monitor options, not config)}. "//" comment keys are dropped (the file stays
valid JSON). Used only by .github/workflows/explore.yml on the explore-routing branch.
"""
import json
import subprocess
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
variants = json.load(open("scripts/pe/explore/variants.json"))["variants"]
v = variants[name]
# variants always start from main's config (copy in base_config.json), not the branch's
cfg = json.load(open("scripts/pe/explore/base_config.json"))
cfg = {k: val for k, val in cfg.items() if k != "//"}
for k in v.get("del", []):
    cfg.pop(k, None)
for k, val in v.get("set", {}).items():
    cfg[k] = val
place(cfg, v)
json.dump(cfg, open("src/config.json", "w"), indent=2)
if v.get("src_overlay"):  # another design version's RTL files, copied over src/
    import glob
    import shutil
    for f in glob.glob(v["src_overlay"] + "/*.v"):
        shutil.copy(f, "src/")
        print("overlay", f)
if v.get("patch"):
    subprocess.run(["git", "apply", v["patch"]], check=True)
print(json.dumps({k: cfg[k] for k in sorted(cfg) if k not in ("MACROS",)}, indent=1))
json.dump(v.get("monitor", {}), open("explore_monitor.json", "w"))
