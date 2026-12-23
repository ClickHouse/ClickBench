#!/usr/bin/env bash
# Build the local UI into site-dist/ from adapter result JSON files.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/lib/site_build.py" --root "$ROOT" --out "${1:-$ROOT/site-dist}"
