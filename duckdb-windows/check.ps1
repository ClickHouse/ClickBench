# Sanity check: the engine is reachable and the query set is intact.
# Windows equivalent of ./check in the POSIX entries.
param(
    [string]$Db = "D:\hitsbench\hits.db"
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path

# 1) engine reachable
$ver = python -c "import duckdb; print(duckdb.__version__)"
if ($LASTEXITCODE -ne 0) { throw "python duckdb module not importable" }
Write-Host "duckdb (python) $ver"

# 2) query set intact
$qs = (Join-Path $here "queries.sql")
if (-not (Test-Path -LiteralPath $qs)) { throw "queries.sql missing" }
$n = (Get-Content -LiteralPath $qs -Raw -Encoding UTF8).Split(';') |
     ForEach-Object { $_.Trim() } | Where-Object { $_ } | Measure-Object
if ($n.Count -ne 43) { throw "queries.sql has $($n.Count) statements, expected 43" }
Write-Host "queries.sql: 43 statements"

# 3) database readable (optional - skipped when not built yet, e.g. before ./load)
if (Test-Path -LiteralPath $Db) {
    $rows = python -c "import duckdb; c=duckdb.connect(r'$Db', read_only=True); print(c.execute('select count(*) from hits').fetchone()[0])"
    if ($LASTEXITCODE -ne 0) { throw "database present but not readable: $Db" }
    Write-Host "hits rows: $rows"
} else {
    Write-Host "database not built yet (run ./load.ps1): $Db"
}

Write-Host "check OK"
