# Build hits.db from the parquet source.
# Windows equivalent of ./load in the POSIX entries.
param(
    [string]$DataDir = "D:\clickbench\data",
    [string]$Db      = "D:\clickbench\hits.db",
    [int]$Threads    = 0,
    [string]$MemoryLimit = "0"      # e.g. "24GB"; "0" = DuckDB default
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$src  = (Join-Path $DataDir "hits.parquet").Replace("\", "/")
$create = (Join-Path $here "create.sql")

if (-not (Test-Path -LiteralPath (Join-Path $DataDir "hits.parquet"))) {
    throw "hits.parquet not found in $DataDir - run ./install.ps1 first"
}
if (Test-Path -LiteralPath $Db) { Remove-Item -LiteralPath $Db -Force }
foreach ($w in @("$Db.wal")) { if (Test-Path -LiteralPath $w) { Remove-Item -LiteralPath $w -Force } }

$py = @"
import duckdb, os, time, sys
db   = r'''$Db'''
src  = r'''$src'''
create_sql = open(r'''$create''', encoding='utf-8').read()

con = duckdb.connect(db)
if $Threads > 0:
    con.execute(f'set threads={$Threads}')
if '$MemoryLimit' != '0':
    con.execute(f"set memory_limit='{$MemoryLimit}'")
con.execute("SET preserve_insertion_order=true")

t = time.time()
con.execute(create_sql)
con.execute(f'''INSERT INTO hits
SELECT * REPLACE (
    make_date(EventDate) AS EventDate,
    epoch_ms(EventTime * 1000) AS EventTime,
    epoch_ms(ClientEventTime * 1000) AS ClientEventTime,
    epoch_ms(LocalEventTime * 1000) AS LocalEventTime)
FROM read_parquet('{src}', binary_as_string=true)''')
print(f"LOAD_TIME={time.time()-t:.1f}")
print(f"DATA_SIZE={os.path.getsize(db)}")
print("rows=", con.execute("SELECT count(*) FROM hits").fetchone()[0])
con.close()
"@

$tmp = Join-Path $env:TEMP "clickbench_load.py"
Set-Content -LiteralPath $tmp -Value $py -Encoding UTF8
python $tmp
if ($LASTEXITCODE -ne 0) { throw "load failed" }
Remove-Item -LiteralPath $tmp -Force
