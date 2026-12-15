#!/usr/bin/env bash
set -euo pipefail

# Install Rust toolchain if not present
if ! command -v cargo &> /dev/null; then
    curl --proto '=https' --tlsv1.2 -sSf https://rustup.rs | sh -s -- -y
    source "$HOME/.cargo/env"
fi

# Compile with native CPU instructions and link-time optimizations
export RUSTFLAGS="-C target-cpu=native -C lto=fat -C codegen-units=1"
cargo build --release
