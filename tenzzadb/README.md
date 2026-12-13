# TenzzaDB

[TenzzaDB](https://github.com/TenzzaLab/TenzzaDB) is an open-source (Apache-2.0), general-purpose single-GPU analytical SQL engine built as a native DuckDB 1.3.0 extension supporting both NVIDIA CUDA and AMD ROCm (zero-LibTorch `libtqex_rocm_fast.so` production runtime).

## Category & Configuration

- **Category**: `enthusiast`
- **Tuning**: `"tuned": "no"` — default `mode="auto"`, zero custom tuning environment variables, standard DuckDB `create.sql` and `queries.sql` (byte-identical to `duckdb/`), zero query-ID lookup or query-result caching, full untruncated TSV result serialization included in every query timing.
- **Durability & Lifecycle**: Uses `../lib/benchmark-common.sh` with `BENCH_DOWNLOAD_SCRIPT="download-hits-parquet-single"`, `BENCH_DURABLE=yes`, and `BENCH_CONCURRENT_DURATION=0`. `./load` ingests `hits.parquet` once into persistent `hits.db` on disk; every query restart drops OS page caches (`drop_caches=3`) and restarts `tenzza_http_server` without reloading data.

## Hardware Tested

### DigitalOcean — NVIDIA H100 SXM5 80 GB (`digitalocean-h100-80gb`)

- **Instance**: DigitalOcean GPU Droplet (`ubuntu-gpu-h100x1-80gb-nyc2`)
- **GPU**: 1× NVIDIA H100 SXM5 80 GB HBM3 (`sm_90` Hopper), CUDA 13.0 / driver 620.70.10
- **Host**: 20 vCPU Intel Xeon Platinum 8468, 235 GiB RAM, 5 TB NVMe, Ubuntu 24.04 LTS
- **Measured Results (`2026-12-13`, `BENCH_DURABLE=yes`, `43/43` genuine `drop_caches=3`)**:
  - **Load Time**: `76.4 s` (`data_size = 23,774,375,936 B` / `22.14 GiB`)
  - **Cold Total (43Q)**: `25.76 s` (shifted geomean `348.41 ms`)
  - **Hot Total (43Q, best of tries 2–3)**: `0.223 s` (`0.2226 s`, shifted geomean `4.76 ms`)
- **Correctness**: 43/43 verified against live stock DuckDB 1.3.0 via 3-stage tie-aware SQL oracle (`0` mismatches, `0` fallbacks, `0` segment-scan fallbacks, zero-LibTorch `libtqex_rocm_fast.so`).

### DigitalOcean — AMD Instinct MI325X 256 GB (`digitalocean-mi325x-256gb`)

- **Instance**: DigitalOcean GPU Droplet (`gpu-mi325x1-256gb-nyc2`)
- **GPU**: 1× AMD Instinct MI325X 256 GB HBM3E (`gfx942`, 304 CUs), ROCm 10.0 / HIP 7.15
- **Host**: 20 vCPU AMD EPYC 9575F, 157 GiB RAM, 5 TB DOSCRATCH NVMe, Ubuntu 24.04.5 LTS
- **Measured Results (`2026-12-13`, `BENCH_DURABLE=yes`, `43/43` genuine `drop_caches=3`)**:
  - **Load Time**: `23.59 s` (`data_size = 18,242,351,104 B` / `16.99 GiB`, `storage_compatibility_version='latest'`)
  - **Cold Total (43Q)**: `11.03 s` (`11.0251 s`, shifted geomean `180.34 ms`)
  - **Hot Total (43Q, best of tries 2–3)**: `0.160 s` (`0.1597 s`, shifted geomean `3.50 ms`)
- **Correctness**: 43/43 verified against live stock DuckDB 1.3.0 via 3-stage tie-aware SQL oracle (`0` mismatches, `0` fallbacks, `0` segment-scan fallbacks, zero-LibTorch `libtqex_rocm_fast.so`).

## Running the Benchmark

```bash
cd tenzzadb
./benchmark.sh
```

For AMD ROCm hosts (e.g., Instinct MI300X / MI325X):

```bash
export ROCM_PATH=/opt/rocm
export AMDGPU_TARGETS=gfx942
export CMAKE_HIP_ARCHITECTURES=gfx942
cd tenzzadb
./benchmark.sh
```
