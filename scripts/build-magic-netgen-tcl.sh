#!/usr/bin/env bash
# Build Magic and Netgen WITH Tcl into tools/magic-tcl and tools/netgen-tcl (no network: uses the
# source trees already in tools/magic-src (8.3.712) and tools/netgen-src (1.5.336), and the
# Tcl/Tk 8.6 dev files of tools/eda). LibreLane runs "magic -dnull -noconsole ..." and
# "netgen -noconsole -batch source ...", which only the Tcl builds accept; the older
# tools/magic + tools/netgen were configured without Tcl ("Can't find tclConfig.sh") and fail
# with "magic: Unknown option '-noconsole'". Used by scripts/harden-local.sh.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MAIN="${MT_MAIN:-$(cd "$REPO" && git rev-parse --path-format=absolute --git-common-dir | sed 's#/.git$##')}"
T="$MAIN/tools"
J=${JOBS:-8}
build() {  # <src> <dst> <extra CFLAGS>
  local src=$1 dst=$2 cflags=$3
  rm -rf "$T/$src-tcl-build"
  cp -a "$T/$src" "$T/$src-tcl-build"
  cd "$T/$src-tcl-build"
  make distclean >/dev/null 2>&1 || true
  CFLAGS="$cflags" ./configure --prefix="$T/$dst" --with-tcl="$T/eda/lib" --with-tk="$T/eda/lib"
  make -j"$J"
  make install
}
build magic-src magic-tcl "-O2 -g"          > "$T/magic-tcl-build.log" 2>&1
build netgen-src netgen-tcl "-O2 -g -std=gnu17" > "$T/netgen-tcl-build.log" 2>&1  # GCC 15 defaults to C23
echo 'quit -noprompt' > "$T/.magic-check.tcl"
"$T/magic-tcl/bin/magic" -dnull -noconsole "$T/.magic-check.tcl" | grep -m1 '^Version'
echo 'puts "netgen ok"; quit' > "$T/.netgen-check.tcl"
"$T/netgen-tcl/bin/netgen" -noconsole -batch source "$T/.netgen-check.tcl" | grep 'netgen ok'
rm -f "$T/.magic-check.tcl" "$T/.netgen-check.tcl"
