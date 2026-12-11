#!/usr/bin/env bash
# Bug injection for the mt_port properties (Plan 2, Task 9): each mutant below is a small,
# realistic RTL bug; formal/port.sby (BMC, depth 24, yices) must fail on every one of them.
# Run from anywhere with the tools on PATH:  formal/port_mutants.sh
# Work folders go to formal/port_mutants/ (git-ignored). Exit status 1 if a mutant survives.
set -u
here=$(cd "$(dirname "$0")" && pwd)
w=$here/port_mutants
JOBS=${JOBS:-$("$here/../scripts/jobs.sh" 1500 1000 1)}
rm -rf "$w"; mkdir -p "$w"
q="'"
muts=(
  "OUT_AT one cycle early|s/wire \[31:0\] odiff    = now1 - otime_n;/wire [31:0] odiff    = now - otime_n;/"
  "TX push accepted when full|s/wire tx_full = tx_cnt == 3.d4;/wire tx_full = 1${q}b0;/"
  "RX write pointer not advanced|s/rxq\[rx_wr\] <= rx_word; rx_wr <= rx_wr + 2.d1;/rxq[rx_wr] <= rx_word;/"
  "WAIT timeout one cycle early|s/wait_pcnt == 16.d1 \& wait_tcnt == 16.d1;/wait_pcnt == 16${q}d2 \& wait_tcnt == 16${q}d1;/"
  "RX sample one cycle late|s/wire sample     = busy \& (phase == half);/wire sample     = busy \& (phase == half + 16${q}d1);/"
  "late START_AT not flagged|s/if (armed_n \&\& sdiff != 32.d0) late <= 1.b1;/if (1${q}b0) late <= 1${q}b1;/"
  "rising edge seen as high level|s/(wcond == 2.d2 \& ~prev_in \& pin_in)/(wcond == 2${q}d2 \& pin_in)/"
  "TX read pointer skips a pop|s/if (can_start) tx_rd <= tx_rd + 2.d1;/if (can_start \&\& tx_cnt != 3${q}d1) tx_rd <= tx_rd + 2${q}d1;/"
  "bit one cycle too long|s/wire last_phase = phase == period - 16.d1;/wire last_phase = phase == period;/"
  "RX pop when empty|s/wire pop_rx  = rd \& woff == R_RX \& ~rx_empty;/wire pop_rx  = rd \& woff == R_RX;/"
  "OUT_AT ignores OUT_VAL|s/oat_pending <= 1.b1; oat_time <= wdata; oat_val <= out_val;/oat_pending <= 1${q}b1; oat_time <= wdata; oat_val <= 1${q}b1;/"
)
run_one() {   # $1 = index, $2 = "name|sed"
    local d=$w/m$1 name=${2%%|*} expr=${2#*|}
    mkdir -p "$d/src" "$d/formal"
    cp "$here/../src/mt_crc.v" "$d/src/"
    sed "$expr" "$here/../src/mt_port.v" > "$d/src/mt_port.v"
    if cmp -s "$here/../src/mt_port.v" "$d/src/mt_port.v"; then
        echo "NOT-APPLIED $name"; return
    fi
    sed -e 's/^bmc: depth .*/bmc: depth 24/' -e '/^bmc: smtbmc bitwuzla/d' \
        -e 's/-D F_ARITH //' "$here/port.sby" > "$d/formal/port.sby"
    if (cd "$d/formal" && sby -f port.sby bmc >/dev/null 2>&1); then
        echo "SURVIVED    $name"
    else
        if grep -q "DONE (FAIL" "$d/formal/port_bmc/logfile.txt"; then echo "KILLED      $name"
        else echo "ERROR       $name"; fi
    fi
}
export -f run_one; export w here
for i in "${!muts[@]}"; do printf '%s\0%s\0' "$i" "${muts[$i]}"; done |
    xargs -0 -n2 -P"$JOBS" bash -c 'run_one "$0" "$1"' | sort | tee "$w/summary.txt"
! grep -qv '^KILLED' "$w/summary.txt"
