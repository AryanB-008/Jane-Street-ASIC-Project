#!/bin/bash
# usage: resume_after_fill.sh <src rundir> <done file to wait for (or "")> <new rundir> <config.json>
# Waits for <done file>, then copies the src run's steps BEFORE OpenROAD.FillInsertion into <new
# rundir> and resumes it from OpenROAD.FillInsertion with <config.json> (which should carry the
# Project.ClearFillers + Project.WriteViews substitutions), through streamout, extraction and LVS.
set -e
src=$1; wait_for=$2; rd=$3; cfg=$4
if [ -n "$wait_for" ]; then while [ ! -f "$wait_for" ]; do sleep 60; done; fi
fill=$(ls -d "$src"/*-openroad-fillinsertion 2>/dev/null | head -1)
if [ -z "$fill" ]; then
  # routing never finished: need the step before fill insertion to exist
  echo "no fill-insertion step in $src (routing did not finish)"; exit 4
fi
n=$(basename "$fill"); n=$((10#${n%%-*}))
rm -rf "$rd"; mkdir -p "$rd"
for d in "$src"/*; do
  b=$(basename "$d"); o=${b%%-*}
  if [[ "$o" =~ ^[0-9]+$ ]] && [ $((10#$o)) -ge $n ]; then continue; fi
  cp -a "$d" "$rd/"
done
exec "$(dirname "${BASH_SOURCE[0]}")/flow.sh" "$rd" "$cfg" --from OpenROAD.FillInsertion
