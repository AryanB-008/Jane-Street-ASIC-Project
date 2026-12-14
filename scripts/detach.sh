#!/usr/bin/env bash
# Run a long job so it survives Claude Code exiting or hitting its usage limit, and saves its
# own result. Owner rule (2026-12-14): every long run goes through this.
#   scripts/detach.sh <name> <command...>      (run from the repo or a worktree root)
# - runs fully detached (setsid nohup, stdin closed) at normal priority (NICE_LEVEL=n to lower it)
# - log:     runs/<name>.log            (stdout+stderr)
# - result:  runs/<name>.done           ("rc=<exit code> start=<time> end=<time> dir=<cwd>")
# - index:   one line appended to runs/INDEX.txt when it starts and when it ends, so a new
#            session can see every job and its outcome at a glance
# Note: a reboot still kills running jobs; finished results stay on disk.
set -euo pipefail
[ $# -ge 2 ] || { echo "usage: $0 <name> <command...>" >&2; exit 2; }
name=$1; shift
mkdir -p runs
log="$PWD/runs/$name.log"; done_f="$PWD/runs/$name.done"; index="$PWD/runs/INDEX.txt"
rm -f "$done_f"
cmd=$(printf '%q ' "$@")
echo "$(date '+%F %T') START $name dir=$PWD log=runs/$name.log cmd=$cmd" >> "$index"
setsid nohup bash -c "
  start=\$(date '+%F %T')
  [ -f scripts/env.sh ] && source scripts/env.sh >/dev/null 2>&1 || true
  nice -n ${NICE_LEVEL:-0} $cmd
  rc=\$?
  end=\$(date '+%F %T')
  echo \"rc=\$rc start=\$start end=\$end dir=$PWD\" > '$done_f'
  echo \"\$end END   $name rc=\$rc log=runs/$name.log\" >> '$index'
" > "$log" 2>&1 < /dev/null &
echo "started $name (pid $!): log runs/$name.log, result runs/$name.done"
