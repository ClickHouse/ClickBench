# pg_yaap

[pg_yaap](https://github.com/yuuch/pg_yaap) is a PostgreSQL extension that intercepts analytical `SELECT` queries and runs them through a DuckDB-inspired C++ optimizer and parallel vectorized pipeline engine directly over standard PostgreSQL heap tables.

## Benchmark Setup

The ClickBench scripts install PostgreSQL 18 from PGDG, build `pg_yaap` from source with Meson and LLVM JIT support enabled, configure `shared_preload_libraries = 'pg_yaap'` and `clickbench.conf`, load `hits.tsv` into standard PostgreSQL heap storage (`hits`), and execute all 43 ClickBench queries plus concurrent QPS tests.

## Running

```bash
./benchmark.sh
```

Environment overrides for `install`:
- `PGVERSION` (default: `18`)
- `PG_YAAP_REPO` (default: `https://github.com/yuuch/pg_yaap.git`)
- `PG_YAAP_REF` (default: `branch4clickbench`)
