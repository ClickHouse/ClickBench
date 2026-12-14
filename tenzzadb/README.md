# TenzzaDB

[TenzzaDB](https://github.com/TenzzaLab/TenzzaDB) is an open-source (Apache-2.0), general-purpose single-GPU analytical SQL engine built as a native DuckDB 1.3.0 extension supporting both NVIDIA CUDA and AMD ROCm (zero-LibTorch `libtqex_rocm_fast.so` production runtime).

## Category & Configuration

- **Category**: `enthusiast`
- **Tuning**: `"tuned": "no"` — default `mode="auto"`, standard columnar ZoneMaps only (`emit_agg_stats=false` by default — zero pre-aggregated block sums or per-value counts), zero custom tuning environment variables, standard DuckDB `create.sql` and `queries.sql` (byte-identical to `duckdb/`), zero query-ID lookup or query-result caching, full untruncated TSV result serialization included in every query timing.
- **Durability & Lifecycle**: Uses `../lib/benchmark-common.sh` with `BENCH_DOWNLOAD_SCRIPT="download-hits-parquet-single"` and `BENCH_DURABLE=yes` (default `BENCH_STARTUP_TRIES=3`, `BENCH_CONCURRENT_CONNECTIONS=10`, `BENCH_CONCURRENT_DURATION=600`). `./load` ingests `hits.parquet` once into TenzzaDB's default durable `.tzdb` v2 columnar storage (`hits.tzdb` + `hits.db` schema shell) on disk; every query restart drops OS page caches (`drop_caches=3`) and restarts `tenzza_http_server` without reloading data.

## Prerequisites

`./install` builds TenzzaDB from a pinned revision (`TQEX_REPO_REF`, overrideable via environment variable) and installs host build tools (`cmake`, `ninja-build`, Python venv), but **does not install GPU toolkits**:

- **NVIDIA CUDA hosts**: Requires the CUDA toolkit (`nvcc`) and NVIDIA GPU driver preinstalled (for example, Ubuntu 24.04 with CUDA toolkit / DigitalOcean GPU Droplet / AWS Deep Learning Base AMI with CUDA).
- **AMD ROCm hosts**: Requires ROCm (`hipcc`, e.g., `/opt/rocm`) and the AMD GPU driver preinstalled.

## Hardware Tested

### DigitalOcean — AMD Instinct MI325X 256 GB (`digitalocean-mi325x-256gb`)

- **Instance**: DigitalOcean GPU Droplet (`gpu-mi325x1-256gb-nyc2`)
- **GPU**: 1× AMD Instinct MI325X 256 GB HBM3E (`gfx942`, 304 CUs), ROCm 10.0 / HIP 7.15
- **Host**: 20 vCPU AMD EPYC 9575F, 157 GiB RAM, 5 TB DOSCRATCH NVMe, Ubuntu 24.04.5 LTS
- **Measured Results (`2026-12-14`, full `lib/benchmark-common.sh`, `BENCH_DURABLE=yes`, `43/43` genuine `drop_caches=3`, `emit_agg_stats=false`, `"tuned": "no"`)**:
  - **Load Time**: `14.086 s` (incl. `sync`; `data_size = 7,839,359,513 B` / `7.30 GiB`, default `.tzdb` v2 columnar compression with standard ZoneMaps only)
  - **Startup Time**: `0.476 s` (median of 3 cold restarts with `drop_caches=3`)
  - **Cold Total (43Q)**: `6.16 s` (`6.1590 s`, shifted geomean `103.28 ms`)
  - **Hot Total (43Q, best of tries 2–3)**: `0.162 s` (`0.1615 s`, shifted geomean `3.54 ms`)
  - **Concurrent QPS (10 connections × 600 s)**: `464.260 QPS` (`concurrent_error_ratio = 0.000`)
- **Correctness**: 43/43 double-pass verified against live stock DuckDB 1.3.0 via 3-stage tie-aware SQL oracle (`86/86` checks, `0` mismatches, `0` fallbacks, zero-LibTorch `libtqex_rocm_fast.so`).

## Running the Benchmark

On NVIDIA CUDA hosts (with `nvcc` preinstalled):

```bash
cd tenzzadb
./benchmark.sh
```

On AMD ROCm hosts (with ROCm / `hipcc` preinstalled, e.g., Instinct MI300X / MI325X):

```bash
export ROCM_PATH=/opt/rocm
export AMDGPU_TARGETS=gfx942
export CMAKE_HIP_ARCHITECTURES=gfx942
cd tenzzadb
./benchmark.sh
```
