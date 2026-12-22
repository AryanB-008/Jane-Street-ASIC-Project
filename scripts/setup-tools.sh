#!/usr/bin/env bash
# Installs every tool the project needs under tools/ (git-ignored). No sudo, no system changes.
# Idempotent: re-running skips what is already there. Remove tools/<name> to force a reinstall.
# Independent installs run in parallel (they are network-bound); downloads resume if interrupted.
# Usage: scripts/setup-tools.sh [JOB...]   (no arguments: every job; e.g. `... sigrok`)
# Options: NO_GPU=1 skips the (large, optional) PyTorch install used for GPU batch simulation.
#          NICE=1 runs everything at lowest CPU priority (use when the machine is busy).
#          MT_TOOLS_DIR=<dir> installs there instead of tools/ (e.g. from a git worktree).
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
T="${MT_TOOLS_DIR:-$REPO/tools}"; mkdir -p "$T/downloads"

# Pinned versions. Update deliberately and record the change in docs/STATUS.md.
OSS_CAD_DATE=2026-12-08
OSS_CAD_URL="https://github.com/YosysHQ/oss-cad-suite-build/releases/download/$OSS_CAD_DATE/oss-cad-suite-linux-x64-${OSS_CAD_DATE//-/}.tgz"
XPACK_VER=15.2.0-1
XPACK_URL="https://github.com/xpack-dev-tools/riscv-none-elf-gcc-xpack/releases/download/v$XPACK_VER/xpack-riscv-none-elf-gcc-$XPACK_VER-linux-x64.tar.gz"
# IHP PDK build validated by LibreLane 3.1.0rc1 (the version tt-gds-action@ttihp27a uses for
# ihp-sg13cmos5l), from librelane/pdk_hashes.yaml, family ihp-sg13.
IHP_PDK_HASH=e73adb4045731ddec21634146d536380057f6a26
CIEL_SPEC='ciel>=3.3.0,<4'
# sigrok-cli (independent protocol decoders for UART/SPI/I2C checks), official AppImage.
SIGROK_URL=https://sigrok.org/download/binary/sigrok-cli/sigrok-cli-0.7.2-x86_64.AppImage
SIGROK_SHA256=49d2f597ec3ed3d71bfeb0465474ec2aac084fa1f66cbb132d996f7c9f50b614

[ "${NICE:-0}" = 1 ] && renice -n 19 $$ >/dev/null
LOG="$T/setup-logs"; mkdir -p "$LOG"

fetch() { # url dest  (resumable)
  [ -f "$2" ] && return 0
  echo "Downloading $(basename "$2")"
  curl -fsSL --retry 5 -C - -o "$2.part" "$1"; mv "$2.part" "$2"
}
untar() { # archive destdir  (gzip on all cores when pigz is present)
  if command -v pigz >/dev/null; then tar -I pigz -xf "$1" -C "$2"; else tar -xzf "$1" -C "$2"; fi
}

job_oss_cad() {
  [ -x "$T/oss-cad-suite/bin/yosys" ] && return 0
  local f="$T/downloads/$(basename "$OSS_CAD_URL")"; fetch "$OSS_CAD_URL" "$f"
  echo "Extracting OSS CAD Suite"; untar "$f" "$T"
}
job_wrappers() { # always regenerated. After OSS CAD Suite: its vvp wrapper forces PYTHONHOME to the bundled Python
  # 3.11, which breaks cocotb running from our venv. Ours runs the same binary without that.
  while [ ! -x "$T/oss-cad-suite/libexec/vvp" ]; do sleep 2; done
  mkdir -p "$T/bin"
  cat > "$T/bin/vvp" <<'W'
#!/usr/bin/env bash
top="$(readlink -f "$(dirname "${BASH_SOURCE[0]}")/../oss-cad-suite")"
exec "$top"/lib/ld-linux-x86-64.so.2 --inhibit-cache --inhibit-rpath "" --library-path "$top"/lib "$top"/libexec/vvp "$@"
W
  chmod +x "$T/bin/vvp"
  # cocotb looks for iverilog next to vvp. A symlink would not do: the OSS CAD wrapper finds its
  # files relative to its own path.
  rm -f "$T/bin/iverilog"
  printf '#!/usr/bin/env bash\nexec "%s/oss-cad-suite/bin/iverilog" "$@"\n' "$T" > "$T/bin/iverilog"
  chmod +x "$T/bin/iverilog"
}
job_gcc() {
  [ -x "$T/riscv-gcc/bin/riscv-none-elf-gcc" ] && return 0
  local f="$T/downloads/$(basename "$XPACK_URL")"; fetch "$XPACK_URL" "$f"
  [ -f "$f.sha" ] || curl -fsSL --retry 5 -o "$f.sha" "$XPACK_URL.sha"
  (cd "$T/downloads" && sha256sum -c "$(basename "$f").sha")
  echo "Extracting RISC-V GCC"; untar "$f" "$T"
  rm -rf "$T/riscv-gcc"; mv "$T/xpack-riscv-none-elf-gcc-$XPACK_VER" "$T/riscv-gcc"
}
job_python_and_pdk() { # the PDK needs ciel from the venv, so it follows the venv
  [ -x "$T/venv/bin/python" ] || python3 -m venv "$T/venv"
  "$T/venv/bin/pip" install -q --upgrade pip
  "$T/venv/bin/pip" install -q -r "$REPO/test/requirements.txt" pyelftools pyserial numpy "$CIEL_SPEC"
  touch "$T/venv/.base-ready"
  if [ ! -d "$T/pdk/ihp-sg13cmos5l/libs.ref" ]; then
    "$T/venv/bin/ciel" enable --pdk-root "$T/pdk" --pdk-family ihp-sg13 "$IHP_PDK_HASH"
  fi
}
job_torch() { # separate job: large download, optional, needs the venv from job_python_and_pdk
  [ "${NO_GPU:-0}" = 1 ] && return 0
  while [ ! -f "$T/venv/.base-ready" ]; do sleep 2; done
  "$T/venv/bin/python" -c 'import torch' 2>/dev/null || "$T/venv/bin/pip" install -q torch
}
job_sigrok() { # sigrok-cli 0.7.2: the AppImage is extracted (FUSE is not assumed)
  local f="$T/downloads/sigrok-cli.AppImage"; fetch "$SIGROK_URL" "$f"
  echo "$SIGROK_SHA256  $f" | sha256sum -c -
  if [ ! -x "$T/sigrok/squashfs-root/usr/bin/sigrok-cli" ]; then
    rm -rf "$T/sigrok"; mkdir -p "$T/sigrok"; chmod +x "$f"
    (cd "$T/sigrok" && "$f" --appimage-extract >/dev/null)
  fi
  # The AppImage bundles an old libgmodule/libselinux that clash with the system glib (its own
  # AppRun fails with "undefined symbol: g_module_open_full"). tools/sigrok/lib links only the
  # bundled libraries the system lacks, plus always sigrok's own and its Python 3.5.
  local have l b
  have=$({ command -v ldconfig >/dev/null && ldconfig -p || /sbin/ldconfig -p; } 2>/dev/null \
         | awk '/x86-64/ {print $1}')
  rm -rf "$T/sigrok/lib"; mkdir -p "$T/sigrok/lib"
  for l in "$T"/sigrok/squashfs-root/usr/lib/*.so*; do
    b=$(basename "$l")
    case $b in libsigrok*|libpython*|libserialport*) ;;
      *) grep -qxF "$b" <<<"$have" && continue ;;
    esac
    ln -s "../squashfs-root/usr/lib/$b" "$T/sigrok/lib/$b"
  done
  mkdir -p "$T/bin"
  cat > "$T/bin/sigrok-cli" <<'W'
#!/usr/bin/env bash
# sigrok-cli from the extracted AppImage in tools/sigrok (made by scripts/setup-tools.sh).
# Runs the bundled binary directly, with the bundled Python 3.5 and protocol decoders.
s="$(readlink -f "$(dirname "${BASH_SOURCE[0]}")/../sigrok")"
r="$s/squashfs-root/usr"
export LD_LIBRARY_PATH="$s/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export PYTHONHOME="$r" PYTHONPATH="$r/share/pyshared" PYTHONDONTWRITEBYTECODE=1
export SIGROKDECODE_DIR="$r/share/libsigrokdecode/decoders"
unset PYTHONSTARTUP PYTHONUSERBASE
exec "$r/bin/sigrok-cli" "$@"
W
  chmod +x "$T/bin/sigrok-cli"
  "$T/bin/sigrok-cli" --version | head -1
}
job_riscv_formal() {
  [ -d "$T/riscv-formal/.git" ] || git clone -q --depth 1 https://github.com/YosysHQ/riscv-formal "$T/riscv-formal"
}

jobs_list="${*:-oss_cad wrappers gcc python_and_pdk torch riscv_formal sigrok}"
for j in $jobs_list; do declare -F "job_$j" >/dev/null || { echo "unknown job: $j"; exit 2; }; done
# torch waits for this marker; only reset it when the venv job runs too.
[[ " $jobs_list " == *" python_and_pdk "* ]] && rm -f "$T/venv/.base-ready"
declare -A pid
for j in $jobs_list; do ( set -e; "job_$j" ) >"$LOG/$j.log" 2>&1 & pid[$j]=$!; done
fail=0
for j in $jobs_list; do
  if wait "${pid[$j]}"; then echo "  ok      $j"; else echo "  FAILED  $j (see tools/setup-logs/$j.log)"; fail=1; fi
done
[ $fail -eq 0 ] && echo "Setup done. Now: source scripts/env.sh && scripts/check-tools.sh"
exit $fail
