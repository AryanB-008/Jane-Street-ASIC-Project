#!/usr/bin/env bash
# Is it safe to restart the PC right now? Prints "SAFE TO RESTART" or the project jobs still
# running (a restart would kill them; finished results and committed work are always safe).
#   scripts/safe-to-restart.sh
# Checks (1) every runs/INDEX.txt (main repo + each agent worktree) for jobs started with
# scripts/detach.sh that have no END line yet, and (2) running heavy project processes, which
# also catches jobs started without detach.sh. The GitHub CI build is never affected.
cd "$(dirname "$0")/.." || exit 2
repo=$PWD
busy=0

echo "== jobs started with scripts/detach.sh that have not finished"
for idx in "$repo/runs/INDEX.txt" "$repo"/.claude/worktrees/*/runs/INDEX.txt; do
  [ -f "$idx" ] || continue
  where=$(dirname "$(dirname "$idx")"); where=${where#"$repo"/}; [ "$where" = "$repo" ] && where=main
  # a name is open if its last START is after its last END
  awk -v where="$where" '
    $3=="START" {last[$4]="START"; t[$4]=$1" "$2}
    $3=="END"   {last[$4]="END"}
    END { for (n in last) if (last[n]=="START") printf "  RUNNING  %-28s started %s  (%s)\n", n, t[n], where }
  ' "$idx" | while read -r line; do
    # ignore entries whose process is gone (e.g. killed by an earlier reboot): .done missing and
    # the log not written in the last 30 minutes
    name=$(echo "$line" | awk '{print $2}')
    base="$repo"; [ "$where" != main ] && base="$repo/$where"
    log="$base/runs/$name.log"
    if [ -f "$log" ] && [ $(( $(date +%s) - $(stat -c %Y "$log") )) -gt 1800 ] && [ ! -f "$base/runs/$name.done" ]; then
      echo "  (stale)  $name: no output for >30 min, probably killed by an earlier reboot ($where)"
    else
      echo "$line"
    fi
  done
done | tee /tmp/.safe_restart_$$
grep "RUNNING" /tmp/.safe_restart_$$ | grep -qv " ci_" && busy=1   # ci_* = read-only CI watchers: harmless to stop
rm -f /tmp/.safe_restart_$$

echo "== heavy project processes running now (elapsed time)"
procs=$(for pid in $(pgrep -f "openroad|vvp|unwrapped/lnx64.o/vivado|sby|yosys|eqy|mcy|gpu_port|Vtop|librelane|pytest"); do
  [ -r /proc/$pid/cwd ] || continue
  cwd=$(readlink /proc/$pid/cwd); case "$cwd" in "$repo"*) ;; *) continue;; esac
  who=${cwd#"$repo"}; who=${who#/.claude/worktrees/}; who=${who%%/*}; [ -z "$who" ] && who=main
  comm=$(cat /proc/$pid/comm 2>/dev/null); case "$comm" in bash|sh|awk|grep|sed|python3) continue;; esac
  prog=$(tr '\0' '\n' < /proc/$pid/cmdline | grep -oE "openroad|vvp|vivado|sby|yosys|eqy|mcy|gpu_port_fuzz|Vtop|librelane|pytest|cocotb" | head -1)
  [ -z "$prog" ] && prog=$comm
  printf "  %-7s %-11s %-26s %s\n" "$pid" "$(ps -o etime= -p $pid | tr -d ' ')" "$who" "$prog"
done | sort -k3,3 -k2,2r)
if [ -n "$procs" ]; then echo "$procs"; busy=1; else echo "  none"; fi

echo
if [ $busy -eq 0 ]; then
  echo "SAFE TO RESTART (no project jobs running; the GitHub build is unaffected)."
else
  echo "NOT SAFE YET: the jobs above would be killed. Wait for them, or restart anyway and"
  echo "relaunch them later (finished results and committed work are kept)."
fi
exit $busy
