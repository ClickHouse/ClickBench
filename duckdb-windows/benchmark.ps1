# Run all 43 queries, 3 times each, and emit a ClickBench-format result JSON.
# Windows equivalent of ../lib/benchmark-common.sh + ../duckdb/benchmark.sh.
param(
    [string]$Db      = "D:\clickbench\hits.db",
    [string]$Out     = "results\i9-10885H-windows.json",
    [int]$Threads    = 0,
    [string]$MemoryLimit = "0",
    [string]$Machine = "",
    [double]$LoadTime = 0,
    [switch]$WarmCache
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$queries = (Join-Path $here "queries.sql").Replace("\", "/")
$dbPath  = (Resolve-Path -LiteralPath $Db).Path
$outPath = if ([System.IO.Path]::IsPathRooted($Out)) { $Out } else { Join-Path $here $Out }

if (-not $Machine) { $Machine = "$env:COMPUTERNAME-windows" }
$outDir = Split-Path -Parent $outPath
if (-not (Test-Path -LiteralPath $outDir)) { New-Item -ItemType Directory -Path $outDir -Force | Out-Null }

if ($WarmCache) { & (Join-Path $here "start.ps1") -Db $dbPath }

$py = @"
import duckdb, json, os, time

db      = r'''$dbPath'''
qs_file = r'''$queries'''
out     = r'''$outPath'''
queries = [q.strip() for q in open(qs_file, encoding='utf-8').read().split(';') if q.strip()]
if len(queries) != 43:
    raise SystemExit(f'expected 43 queries, found {len(queries)}')

THREADS = $Threads
MEM = '$MemoryLimit'

con = duckdb.connect(db, read_only=True)
if THREADS > 0:
    con.execute(f'SET threads={THREADS}')
if MEM != '0':
    con.execute(f"SET memory_limit='{MEM}'")

result = []
t0 = time.time()
for i, q in enumerate(queries, 1):
    row = []
    for r in range(3):
        s = time.time()
        con.execute(q).fetchall()
        row.append(round(time.time() - s, 3))
    result.append(row)
    print(f'Q{i:02d} {row}  [{time.time()-t0:.0f}s]', flush=True)
con.close()

payload = {
    'system': 'DuckDB (Windows)',
    'date': time.strftime('%Y-%m-%d'),
    'machine': '$Machine',
    'cluster_size': 1,
    'proprietary': 'no',
    'hardware': 'cpu',
    'tuned': 'no',
    'tags': ['C++', 'column-oriented', 'DuckDB derivative', 'embedded'],
    'load_time': $LoadTime,
    'data_size': os.path.getsize(db),
    'concurrent_qps': None,
    'concurrent_error_ratio': None,
    'startup_time': 0,
    'result': result,
}
json.dump(payload, open(out, 'w'), indent=1)
print('WROTE', out)
print('total(hot) =', round(sum(r[2] for r in result), 1), 's')
"@

$tmp = Join-Path $env:TEMP "clickbench_bench.py"
Set-Content -LiteralPath $tmp -Value $py -Encoding UTF8
python $tmp
$code = $LASTEXITCODE
Remove-Item -LiteralPath $tmp -Force
if ($code -ne 0) { throw "benchmark failed" }

# sanity: the JSON must parse and contain 43 rows of 3
$j = Get-Content -LiteralPath $outPath -Raw | ConvertFrom-Json
if ($j.result.Count -ne 43) { throw "result JSON has $($j.result.Count) rows, expected 43" }
Write-Host ("result OK: {0} queries, total hot {1:N1}s" -f $j.result.Count, (($j.result | ForEach-Object { $_[2] }) | Measure-Object -Sum).Sum)
