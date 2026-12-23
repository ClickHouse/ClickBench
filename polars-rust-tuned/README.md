# Polars Rust Tuned Runner

This directory contains a native Rust HTTP runner (`axum` + `tokio`) directly linked against the `polars` Rust crate, bypassing Python/ASGI serialization overhead while operating in `stateless` Parquet scan mode.

## Key Optimizations
* **Native Rust Execution:** Eliminates Python runtime interpretation, `eval()` parsing, and string serialization bottlenecks.
* **Custom Memory Allocator:** Uses `mimalloc` as the global allocator to reduce allocation contention across 96 threads.
* **Compiler & Hardware Tuning:** Compiled with `RUSTFLAGS="-C target-cpu=native -C lto=fat -C codegen-units=1"` to leverage native SIMD/AVX-512 instructions and locked to 96 physical cores via `POLARS_MAX_THREADS=96` and `RAYON_NUM_THREADS=96`.
