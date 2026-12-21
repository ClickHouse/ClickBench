# Run all 43 queries, 3 times each, and emit a ClickBench-format result JSON.
# Windows equivalent of ../lib/benchmark-common.sh + ../duckdb/benchmark.sh.
#
# Cold-run handling (per review on PR #4365):
#   - run 0 of every query is executed in a FRESH python process, so the
#     buffer pool and prepared statements of the previous query are gone;
#   - if Sysinternals RAMMap is present, the standby list is emptied
#     (RAMMap.exe -Es) immediately before that run.
#   - runs 1 and 2 reuse one long-lived connection, which is what "hot" means.
#
# Windows still cannot drop the page cache the way /proc/sys/vm/drop_caches
# does on Linux, so run 0 remains optimistic. The entry is tagged `no-cold`.
param(
    [string]$Db      = "D:\clickbench\hits.db",
    [string]$Out     = "results\i9-10885H-windows.json",
    [int]$Threads    = 0,
    [string]$MemoryLimit = "0",
    [string]$Machine = "",
    [double]$LoadTime = 0,
    [string]$RamMap  = "",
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

# Locate RAMMap unless one was passed explicitly.
if (-not $RamMap) {
    foreach ($cand in @("$env:ProgramFiles\Sysinternals\RAMMap64.exe",
                        "$env:ProgramFiles\Sysinternals\RAMMap.exe",
                        "C:\Sysinternals\RAMMap64.exe",
                        "C:\Sysinternals\RAMMap.exe")) {
        if (Test-Path -LiteralPath $cand) { $RamMap = $cand; break }
    }
    if (-not $RamMap) {
        $cmd = Get-Command RAMMap64.exe, RAMMap.exe -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($cmd) { $RamMap = $cmd.Source }
    }
}
if ($RamMap) { Write-Host "RAMMap: $RamMap (standby list will be emptied before each cold run)" }
else         { Write-Host "RAMMap not found - cold runs get a fresh process only, no standby-list drop" }

if ($WarmCache) { & (Join-Path $here "start.ps1") -Db $dbPath }

$py = @"
import duckdb, json, os, subprocess, sys, tempfile, time

db      = r'''$dbPath'''
qs_file = r'''$queries'''
out     = r'''$outPath'''
rammap  = r'''$RamMap'''

queries = [q.strip() for q in open(qs_file, encoding='utf-8').read().split(';') if q.strip()]
if len(queries) != 43:
    raise SystemExit(f'expected 43 queries, found {len(queries)}')

THREADS = $Threads
MEM = '$MemoryLimit'

# One query, one fresh process. Emits the elapsed seconds on stdout.
ONE = '''
import duckdb, sys, time
db, q, threads, mem = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
con = duckdb.connect(db, read_only=True)
if threads > 0:
    con.execute('SET threads=' + str(threads))
if mem != '0':
    con.execute("SET memory_limit='" + mem + "'")
s = time.time()
con.execute(q).fetchall()
print('%.3f' % (time.time() - s))
con.close()
'''

one_py = os.path.join(tempfile.gettempdir(), 'clickbench_one.py')
with open(one_py, 'w', encoding='utf-8') as f:
    f.write(ONE)

def drop_standby():
    if rammap and os.path.exists(rammap):
        try:
            subprocess.run([rammap, '-Es'], capture_output=True, timeout=120)
        except Exception as e:
            print('rammap failed:', e, file=sys.stderr, flush=True)
        try:
            subprocess.run([rammap, '-Et'], capture_output=True, timeout=120)
        except Exception:
            pass

def cold_run(q):
    p = subprocess.run([sys.executable, one_py, db, q, str(THREADS), MEM],
                       capture_output=True, text=True)
    if p.returncode != 0:
        raise SystemExit('cold run failed: ' + p.stderr[-500:])
    return float(p.stdout.strip().splitlines()[-1])

hcon = duckdb.connect(db, read_only=True)
if THREADS > 0:
    hcon.execute(f'SET threads={THREADS}')
if MEM != '0':
    hcon.execute(f"SET memory_limit='{MEM}'")

result = []
t0 = time.time()
for i, q in enumerate(queries, 1):
    row = []
    drop_standby()
    row.append(round(cold_run(q), 3))
    for r in range(2):
        s = time.time()
        hcon.execute(q).fetchall()
        row.append(round(time.time() - s, 3))
    result.append(row)
    print(f'Q{i:02d} {row}  [{time.time()-t0:.0f}s]', flush=True)
hcon.close()

payload = {
    'system': 'DuckDB (Windows)',
    'date': time.strftime('%Y-%m-%d'),
    'machine': '$Machine',
    'cluster_size': 1,
    'proprietary': 'no',
    'hardware': 'cpu',
    'tuned': 'no',
    'tags': ['C++', 'column-oriented', 'DuckDB derivative', 'embedded', 'no-cold'],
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
