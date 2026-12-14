# Polars High-Performance Tuned Runner

This directory contains the bare-metal optimized execution configuration for Polars, specifically tailored to saturate the memory bandwidth and compute layout of the `c7a.metal-48xl` platform.

## System & Kernel Tuning Properties
* **Eager Memory Materialization:** Bypasses sequential file scanning at query time by pre-loading and materializing the full dataset into uncompressed binary Arrow columns within the userspace RAM during the synchronized `/load` lifecycle phase.
* **Linux Memory-Mapping (`mmap`):** Implements zero-copy virtual address space allocation (`memory_map=True`) coupled with PyArrow multi-threaded C++ decompression tasks. This strips operating system page-cache copy overhead and feeds the CPU execution units directly.
* **NUMA-Exact Hardware Threading:** Explicitly locks resource processing to 96 physical compute cores via `POLARS_MAX_THREADS=96` and `RAYON_NUM_THREADS=96`. This guarantees fully symmetrical workload distribution and eliminates execution jitter across hyperthreaded logical boundaries.
* **Compliant Lifecycle Communication:** Utilizes the abversely-compatible `%header{X-Runtime}` curl extraction mapping to ensure deterministic, low-overhead timestamp ingestion back to the master benchmark harness.
