#!/usr/bin/env bash
# ClickBench driver shim for the Windows-native entry.
#
# Why this file exists: every other entry in this repository is POSIX bash and
# execs ../lib/benchmark-common.sh, which clears the page cache through
# /proc/sys/vm/drop_caches between runs. Windows has no equivalent syscall, so
# this entry ships its own driver (benchmark.ps1) and keeps the standard
# scripts under their POSIX names where they still make sense.
#
# This shim is what a maintainer runs on a machine that has BOTH bash and
# pwsh (Git Bash / WSL with pwsh on PATH, or a Windows CI runner). On a plain
# Linux host there is no pwsh and the entry cannot run at all, so it exits with
# a clear message instead of failing somewhere deeper.
#
# Contract emitted:
#
#   Load time: <seconds>
#   Data size: <bytes>
#   43 lines of the form [1.234, 5.678, 9.012],
#
# Cold-cache caveat (documented in README.md): a Windows run cannot drop the
# OS page cache the way the Linux entries do. The first column is
# "fresh process, warm OS cache" rather than a true cold read. The entry is
# tagged `no-cold` for that reason.
set -e

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# --- preconditions -----------------------------------------------------------
if ! command -v pwsh >/dev/null 2>&1; then
  echo "duckdb-windows is a Windows-native entry: it needs pwsh (PowerShell 7)." >&2
  echo "Install it (https://learn.microsoft.com/powershell/scripting/install/installing-powershell-on-linux)" >&2
  echo "or run this entry on a Windows machine." >&2
  exit 2
fi

DATA_DIR="${DATA_DIR:-${TEMP:-/tmp}/clickbench-data}"
DB="${DB:-${TEMP:-/tmp}/hits.db}"
LOAD_TIME="${LOAD_TIME:-}"

win() { cygpath -w "$1" 2>/dev/null || echo "$1"; }
DB_WIN="$(win "$DB")"
DATA_WIN="$(win "$DATA_DIR")"
OUT="$(win "$here/results/run.json")"

# --- bring the database up if it is not there yet ----------------------------
# install + load are what benchmark-common.sh does for the POSIX entries.
if [ ! -f "$DB" ]; then
  pwsh -NoProfile -File "$here/install.ps1" -DataDir "$DATA_WIN"

  load_start=$(date +%s)
  pwsh -NoProfile -File "$here/load.ps1" -DataDir "$DATA_WIN" -Db "$DB_WIN"
  LOAD_TIME=$(( $(date +%s) - load_start ))
fi

if [ -z "$LOAD_TIME" ]; then
  echo "hits.db already exists and LOAD_TIME is not set; pass LOAD_TIME=<seconds>" >&2
  echo "or remove the database so this script builds it." >&2
  exit 2
fi

# --- run ---------------------------------------------------------------------
pwsh -NoProfile -File "$here/benchmark.ps1" \
  -Db "$DB_WIN" -Out "$OUT" -LoadTime "$LOAD_TIME"

# --- re-emit in the harness contract format ---------------------------------
pwsh -NoProfile -Command "
\$j = Get-Content -LiteralPath '$OUT' -Raw | ConvertFrom-Json
Write-Output ('Load time: ' + [math]::Round(\$j.load_time))
Write-Output ('Data size: ' + \$j.data_size)
foreach (\$r in \$j.result) {
  Write-Output ('[' + \$r[0] + ', ' + \$r[1] + ', ' + \$r[2] + '],')
}
"
