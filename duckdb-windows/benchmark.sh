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
# pwsh (Git Bash / WSL with pwsh on PATH). It forwards to benchmark.ps1 and
# prints the three things the harness contract requires:
#
#   Load time: <seconds>
#   Data size: <bytes>
#   43 lines of the form [1.234, 5.678, 9.012],
#
# Cold-cache caveat (documented in README.md): a Windows run cannot drop the
# OS page cache the way the Linux entries do. We approximate a cold start by
# launching a fresh process per query in benchmark.ps1, so the first column is
# "fresh process, warm OS cache" rather than a true cold read.
set -e

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

DB="${DB:-${TEMP:-/tmp}/hits.db}"
DB_WIN="$(cygpath -w "$DB" 2>/dev/null || echo "$DB")"
OUT="$(cygpath -w "$here/results/run.json" 2>/dev/null || echo "$here/results/run.json")"

pwsh -NoProfile -File "$here/benchmark.ps1" -Db "$DB_WIN" -Out "$OUT"

# Re-emit in the harness contract format, derived from the JSON.
pwsh -NoProfile -Command "
\$j = Get-Content -LiteralPath '$OUT' -Raw | ConvertFrom-Json
Write-Output ('Load time: ' + [math]::Round(\$j.load_time))
Write-Output ('Data size: ' + \$j.data_size)
foreach (\$r in \$j.result) {
  Write-Output ('[' + \$r[0] + ', ' + \$r[1] + ', ' + \$r[2] + '],')
}
"
