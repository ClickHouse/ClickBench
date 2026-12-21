# Fetch the ClickBench hits dataset (single parquet, ~13.8 GB).
# Windows equivalent of lib/download-hits-parquet-single.
param(
    [string]$DataDir = "D:\clickbench\data"
)

$ErrorActionPreference = "Stop"
$url  = "https://datasets.clickhouse.com/hits_compatible/athena/hits.parquet"
$dest = Join-Path $DataDir "hits.parquet"

New-Item -ItemType Directory -Path $DataDir -Force | Out-Null

if (Test-Path -LiteralPath $dest) {
    $have = (Get-Item -LiteralPath $dest).Length
    Write-Host ("hits.parquet already present: {0:N2} GB" -f ($have / 1GB))
    exit 0
}

Write-Host "downloading $url"
# curl.exe ships with Windows 10 1803+; -C - resumes a partial file.
& curl.exe -L --retry 5 --retry-delay 5 -C - -o $dest $url
if ($LASTEXITCODE -ne 0) { throw "download failed (curl exit $LASTEXITCODE)" }

$size = (Get-Item -LiteralPath $dest).Length
Write-Host ("downloaded {0:N2} GB" -f ($size / 1GB))
if ($size -lt 14000000000) { throw "file looks truncated: $size bytes" }
