# Print the database size in bytes (Windows equivalent of ./data-size).
param(
    [string]$Db = "D:\clickbench\hits.db"
)

$ErrorActionPreference = "Stop"
if (-not (Test-Path -LiteralPath $Db)) { throw "database not found: $Db" }
# NB: ClickBench compares this against the compressed data size, so the
# on-disk byte count of hits.db is the correct value (not the in-memory size).
(Get-Item -LiteralPath $Db).Length
