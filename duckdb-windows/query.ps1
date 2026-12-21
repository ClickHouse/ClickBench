# Run a single query and print its runtime in seconds.
# Windows equivalent of ./query in the POSIX entries.
param(
    [Parameter(Mandatory=$true)][string]$Sql,
    [string]$Db = "D:\clickbench\hits.db",
    [int]$Threads = 0
)

$ErrorActionPreference = "Stop"
if (-not (Test-Path -LiteralPath $Db)) { throw "database not found: $Db" }

$py = @"
import duckdb, time, sys
con = duckdb.connect(r'''$Db''', read_only=True)
if $Threads > 0:
    con.execute(f'set threads={$Threads}')
q = r'''$Sql'''
s = time.time()
con.execute(q).fetchall()
el = time.time() - s
print(f"Run Time (s): real {el:.3f}")
"@
$tmp = Join-Path $env:TEMP "clickbench_query.py"
Set-Content -LiteralPath $tmp -Value $py -Encoding UTF8
python $tmp
Remove-Item -LiteralPath $tmp -Force
