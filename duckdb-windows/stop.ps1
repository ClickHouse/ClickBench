# DuckDB is embedded: every query runs in a fresh Python process, so there is
# no daemon to stop. The POSIX entry uses this hook to drop stale WAL files
# that can make a snapshot fail to open. Same idea here.
param(
    [string]$Db = "D:\clickbench\hits.db"
)

$stale = @("$Db.wal", (Join-Path (Split-Path -Parent $Db) "hits.db.wal"))
foreach ($w in $stale) {
    if (Test-Path -LiteralPath $w) {
        Remove-Item -LiteralPath $w -Force -ErrorAction SilentlyContinue
        Write-Host "removed $w"
    }
}
exit 0
