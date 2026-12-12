#!/usr/bin/env bash
# Prints how many parallel jobs fit on this machine RIGHT NOW, so every runner fills the spare
# capacity. The owner no longer runs Brave/VS Code alongside (2026-12-12): only a small OS margin.
#   scripts/jobs.sh [MB_PER_JOB] [MAX] [CORES_PER_JOB]
# Keeps RESERVE_CORES (default 1) core and RESERVE_MB (default 1024) MB RAM free (avoids the OOM killer). Busy cores
# are measured over half a second from /proc/stat (the load average lags by a minute).
# Override with JOBS=<n>.
MB_PER_JOB=${1:-300}
MAX=${2:-1000}
CPJ=${3:-1}
if [ -n "${JOBS:-}" ]; then echo "$JOBS"; exit 0; fi
RESERVE_CORES=${RESERVE_CORES:-1}
RESERVE_MB=${RESERVE_MB:-1024}
cores=$(nproc)
read -r _ u1 n1 s1 i1 w1 q1 sq1 st1 _ < /proc/stat
sleep 0.5
read -r _ u2 n2 s2 i2 w2 q2 sq2 st2 _ < /proc/stat
busy=$(( (u2+n2+s2+q2+sq2+st2) - (u1+n1+s1+q1+sq1+st1) ))
total=$(( busy + (i2+w2) - (i1+w1) ))
load=$(( total > 0 ? (busy * cores + total / 2) / total : 0 ))   # busy cores, rounded
avail_mb=$(awk '/MemAvailable/ {printf "%d", $2 / 1024}' /proc/meminfo)
by_cpu=$(( (cores - RESERVE_CORES - load) / CPJ ))
by_mem=$(( (avail_mb - RESERVE_MB) / MB_PER_JOB ))
j=$(( by_cpu < by_mem ? by_cpu : by_mem ))
[ "$j" -gt "$MAX" ] && j=$MAX
[ "$j" -lt 1 ] && j=1
echo "$j"
