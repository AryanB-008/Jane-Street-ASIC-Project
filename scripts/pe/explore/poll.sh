#!/usr/bin/env bash
# Read-only: list explore/gds check runs for a commit and their annotations (public API, no login).
# usage: poll.sh <sha> [annotations: 1|0] [name filter regex]
# Unauthenticated limit is 60 requests/hour: 1 + one per check run with annotations.
sha=$1; ann=${2:-1}; filt=${3:-.}
R=https://api.github.com/repos/AryanB-008/Jane-Street-ASIC-Project
j=$(curl -s "$R/commits/$sha/check-runs?per_page=100")
echo "$j" | python3 -c '
import json,sys
d=json.load(sys.stdin)
if "check_runs" not in d: print(d); sys.exit()
for c in sorted(d["check_runs"], key=lambda c:c["name"]):
    print(c["id"], c["name"], c["status"], c["conclusion"], c["started_at"], c["completed_at"], "ann=%d" % c["output"]["annotations_count"])
' | tee /dev/stderr | while read id name rest; do
  [ "$ann" = 1 ] || continue
  echo "$name" | grep -qE "$filt" || continue
  echo "$rest" | grep -q "ann=0" && continue
  curl -s "$R/check-runs/$id/annotations?per_page=100" | python3 -c '
import json,sys
for a in json.load(sys.stdin):
    print("  [%s] %s: %s" % (a["annotation_level"], a["title"], a["message"]))'
done 2>/dev/null
curl -sI "$R" | grep -i "x-ratelimit-remaining"
