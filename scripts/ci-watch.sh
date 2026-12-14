#!/usr/bin/env bash
# Read-only watch of one CI workflow run for a commit (public GitHub API, no login).
# Only use with the owner's permission for that run (CLAUDE.md GitHub rule).
#   scripts/ci-watch.sh <sha-prefix> [workflow=gds]   -> prints the final status/conclusion
sha=$1; wf=${2:-gds}
while true; do
  s=$(curl -s "https://api.github.com/repos/AryanB-008/Jane-Street-ASIC-Project/actions/runs?per_page=15" | python3 -c "
import sys,json
rs=[r for r in json.load(sys.stdin).get('workflow_runs',[]) if r['head_sha'].startswith('$sha') and r['name']=='$wf']
print(f\"{rs[0]['status']} {rs[0]['conclusion']} {rs[0]['html_url']}\" if rs else 'none')" 2>/dev/null)
  case "$s" in completed*) echo "$(date '+%F %T') $wf $sha: $s"; [[ "$s" == *success* ]]; exit $?;; esac
  sleep 240
done
