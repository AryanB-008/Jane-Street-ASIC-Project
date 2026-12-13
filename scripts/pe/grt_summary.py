#!/usr/bin/env python3
"""One-line GRT (and DRT) summary from an OpenROAD log of scripts/pe/flow.tcl with PE_ROUTE=1:
per-layer usage % and overflow from GRT's final congestion report, total wirelength, and the
DRT violation count after each detailed-routing iteration (if any)."""
import re, sys

log = open(sys.argv[1]).read()
i = log.rfind("Final congestion report")
out = []
if i >= 0:
    for m in re.finditer(r"^(Metal\d|Total)\s+(\d+)\s+(\d+)\s+([\d.]+)%\s+(\d+)\s*/\s*(\d+)\s*/\s*(\d+)",
                         log[i:i + 3000], re.M):
        name, res, dem, use, oh, ov, tot = m.groups()
        if name == "Metal1" and res == "0":
            continue
        out.append(f"{name}={use}%/ov{tot}")
w = re.findall(r"Total wirelength: (\d+) um", log)
if w:
    out.append(f"WL={int(w[-1])}")
d = re.findall(r"Number of violations = (\d+)", log)
if d:
    out.append("DRT=" + ",".join(d))
print("GRT " + " ".join(out) if out else "GRT (no report)")
