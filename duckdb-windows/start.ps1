# Warm the Windows file cache for the database file.
#
# The POSIX entries do: sync; echo 3 > /proc/sys/vm/drop_caches  (drop, then
# let the first query warm it). Windows has no such switch. Instead we do the
# opposite and prefetch the whole DB into the system file cache, so that the
# "cold" column measures process-cold + cache-warm rather than a mix of page
# faults from spinning rust. This deviation is documented in README.md.
param(
    [string]$Db = "D:\clickbench\hits.db"
)

$ErrorActionPreference = "Stop"
if (-not (Test-Path -LiteralPath $Db)) { throw "database not found: $Db" }

$size = (Get-Item -LiteralPath $Db).Length
Write-Host ("prefetching {0:N2} GB into the file cache" -f ($size / 1GB))

$buf  = New-Object byte[] (16MB)
$fs   = [System.IO.File]::OpenRead($Db)
$sw   = [System.Diagnostics.Stopwatch]::StartNew()
$read = 0
try {
    while (($n = $fs.Read($buf, 0, $buf.Length)) -gt 0) { $read += $n }
} finally {
    $fs.Close()
}
$sw.Stop()
Write-Host ("read {0:N1} GB in {1:N0}s ({2:N0} MB/s)" -f ($read/1GB), $sw.Elapsed.TotalSeconds, ($read/1MB/$sw.Elapsed.TotalSeconds))
