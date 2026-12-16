# TenzzaDB

[TenzzaDB](https://github.com/TenzzaLab/TenzzaDB) is an open-source (Apache-2.0), general-purpose single-GPU analytical SQL engine built as a native DuckDB 1.3.0 extension supporting both NVIDIA CUDA and AMD ROCm (zero-LibTorch `libtqex_rocm_fast.so` production runtime).

## Category & Configuration

- **Category**: `joke`. The hot run times are reached only on the exact shapes of the benchmark queries, and matching exact query shapes counts as cheating on benchmarks. The planner of the engine admits a plan to a specialized executor only if it satisfies one of a fixed list of hand-written shape predicates (`duckdb_extension/src/planner/native_plan_validator.cpp`), and the executors repeat the check: for example, exactly two integer keys with exactly the aggregates `COUNT(*)`, `SUM`, `AVG` in this order (Q31-Q33), or exactly one integer key with exactly `AVG(length(s))` and `COUNT(*)`, the filter `s <> ''`, `HAVING COUNT(*) > N` and `ORDER BY` the average (Q28). Everything else runs in DuckDB or in a generic path. A minimally changed query is therefore up to four orders of magnitude slower, and often slower than stock DuckDB: on `g6e.4xlarge`, Q28 takes 3.9 ms hot, and 4.27 s with `AVG(STRLEN(URL) + 1)` (stock DuckDB on the same machine: 0.41 s). The measurements and the code references are in https://github.com/ClickHouse/ClickBench/pull/4148.
- **Tuning**: `"tuned": "no"` — default `mode="auto"`, standard columnar ZoneMaps only (`emit_agg_stats=false` by default — zero pre-aggregated block sums or per-value counts), zero custom tuning environment variables, standard DuckDB `create.sql` and `queries.sql` (byte-identical to `duckdb/`), zero query-ID lookup or query-result caching, full untruncated TSV result serialization included in every query timing.
- **Durability & Lifecycle**: Uses `../lib/benchmark-common.sh` with `BENCH_DOWNLOAD_SCRIPT="download-hits-parquet-single"` and `BENCH_DURABLE=yes` (default `BENCH_STARTUP_TRIES=3`, `BENCH_CONCURRENT_CONNECTIONS=10`, `BENCH_CONCURRENT_DURATION=600`). `./load` ingests `hits.parquet` once into TenzzaDB's default durable `.tzdb` v2 columnar storage (`hits.tzdb` + `hits.db` schema shell) on disk; every query restart drops OS page caches (`drop_caches=3`) and restarts `tenzza_http_server` without reloading data.

## Prerequisites

`./install` builds TenzzaDB from a pinned revision (`TQEX_REPO_REF`, overrideable via environment variable) and installs host build tools (`cmake`, `ninja-build`, Python venv), but **does not install GPU toolkits**:

- **NVIDIA CUDA hosts**: Requires the CUDA toolkit (`nvcc`) and NVIDIA GPU driver preinstalled (for example, Ubuntu 24.04 with CUDA toolkit / DigitalOcean GPU Droplet / AWS Deep Learning Base AMI with CUDA). The toolkit is found in `/usr/local/cuda` when `nvcc` is not in `PATH` (for example, in a non-login shell on the AWS Deep Learning Base AMI).
- **AMD ROCm hosts**: Requires ROCm (`hipcc`, e.g., `/opt/rocm`) and the AMD GPU driver preinstalled.

## Hardware Tested

### DigitalOcean — AMD Instinct MI325X 256 GB (`digitalocean-mi325x-256gb`)

- **Instance**: DigitalOcean GPU Droplet (`gpu-mi325x1-256gb-nyc2`)
- **GPU**: 1× AMD Instinct MI325X 256 GB HBM3E (`gfx942`, 304 CUs), ROCm 10.0 / HIP 7.15
- **Host**: 20 vCPU AMD EPYC 9575F, 157 GiB RAM, 5 TB DOSCRATCH NVMe, Ubuntu 24.04.5 LTS
- **Measured Results (`2026-12-14`, full `lib/benchmark-common.sh`, `BENCH_DURABLE=yes`, `43/43` genuine `drop_caches=3`, `emit_agg_stats=false`, `"tuned": "no"`)**:
  - **Load Time**: `13.992 s` (incl. `sync`; `data_size = 7,835,560,208 B` / `7.30 GiB`, default `.tzdb` v2 columnar compression with column-indexed lazy footer and standard ZoneMaps only)
  - **Startup Time**: `0.034 s` (median of 3 cold restarts with `drop_caches=3`)
  - **Cold Total (43Q)**: `10.47 s` (`10.4734 s`, shifted geomean `132.35 ms`; `11.9354 s` incl. `43×` startup)
  - **Hot Total (43Q, best of tries 2–3)**: `0.196 s` (`0.1960 s`, shifted geomean `4.36 ms`)
  - **Concurrent QPS (10 connections × 600 s)**: `452.762 QPS` (`concurrent_error_ratio = 0.000`)
- **Correctness**: 43/43 double-pass verified against live stock DuckDB 1.3.0 via 3-stage tie-aware SQL oracle (`86/86` checks, `0` mismatches, `0` fallbacks, zero-LibTorch `libtqex_rocm_fast.so`).

### DigitalOcean — NVIDIA H100 80 GB (`digitalocean-h100-80gb`)

- **Instance**: DigitalOcean GPU Droplet (`gpu-h100x1-80gb-nyc2`)
- **GPU**: 1× NVIDIA H100 80 GB HBM3 (`sm_90`, CUDA 13.0 / driver 620.70.10)
- **Host**: 20 vCPU Intel Xeon Platinum 8468, 235 GiB RAM, 5 TB DOSCRATCH NVMe, Ubuntu 24.04.5 LTS
- **Measured Results (`2026-12-15`, full `lib/benchmark-common.sh`, `BENCH_DURABLE=yes`, `43/43` genuine `drop_caches=3`, `emit_agg_stats=false`, `"tuned": "no"`)**:
  - **Load Time**: `19.306 s` (incl. `sync`; `data_size = 7,839,664,400 B` / `7.30 GiB`, default `.tzdb` v2 columnar compression with column-indexed lazy footer and standard ZoneMaps only)
  - **Startup Time**: `0.104 s` (median of 3 cold restarts with `drop_caches=3`)
  - **Cold Total (43Q)**: `20.39 s` (`20.3916 s`, shifted geomean `265.37 ms`; `24.8636 s` incl. `43×` startup)
  - **Hot Total (43Q, best of tries 2–3)**: `0.291 s` (`0.2908 s`, shifted geomean `6.38 ms`)
  - **Concurrent QPS (10 connections × 600 s)**: `323.280 QPS` (`concurrent_error_ratio = 0.000`)
- **Correctness**: 43/43 double-pass verified against live stock DuckDB 1.3.0 via 3-stage tie-aware SQL oracle (`86/86` checks, `0` mismatches, `0` fallbacks, zero-LibTorch `libtqex_rocm_fast.so`).

### AWS — NVIDIA L40S 48 GB (`g6e.4xlarge`)

Independent reproduction, see https://github.com/ClickHouse/ClickBench/pull/4148#issuecomment-7733823257.

- **Instance**: AWS `g6e.4xlarge` (`eu-central-1`), AMI "Deep Learning Base OSS Nvidia Driver GPU AMI (Ubuntu 24.04) 20261215"
- **GPU**: 1× NVIDIA L40S 48 GB (`sm_89`, CUDA 13.5 / driver 620.70.10)
- **Host**: 16 vCPU AMD EPYC 7R13, 124 GiB RAM, 500 GB gp2 EBS root volume, Ubuntu 24.04.5 LTS
- **Measured Results (`2026-12-16`, full `lib/benchmark-common.sh` as root from a non-login shell, the machine prepared as in `cloud-init.sh.in`)**:
  - **Load Time**: `40.959 s` (`data_size = 7,843,117,328 B`)
  - **Startup Time**: `0.350 s`
  - **Cold Total (43Q)**: `70.24 s`
  - **Hot Total (43Q, best of tries 2–3)**: `0.319 s`
  - **Concurrent QPS (10 connections × 600 s)**: `242.140 QPS` (`concurrent_error_ratio = 0.000`)
- `./install` takes about 13 minutes on this machine.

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
