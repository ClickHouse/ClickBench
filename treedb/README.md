# TreeDB

[TreeDB](https://github.com/tree-db/treedb) ([treedb.dev](https://treedb.dev)) is an open-source (MIT) embedded and client-server database written in Go with a native columnar engine and PostgreSQL v3 wire protocol server (`treedb-pgwire`). Run `./benchmark.sh` from this directory on Ubuntu 24.04 (`x86_64` or `arm64`).

## Scripts

- `install` installs the checksum-verified Go `1.26.12` toolchain, builds `treedb-pgwire` (`CGO_ENABLED=0`) from the pinned [`e333e6d1`](https://github.com/tree-db/treedb/tree/e333e6d1d535edec0b0a12d39f99f3a613c0084d) commit, installs `postgresql-client`, and configures a `systemd` service listening on `127.0.0.1:5432` with `-durability durable`, `-default-engine column`, and `-compression-profile balanced`.
- `load` recreates the `hits` table (`create.sql`, using `ENGINE = column WITH (omit_primary_key_index = true) ORDER BY (CounterID, EventDate, UserID)`), loads `hits.parquet` via `COPY hits FROM '$PWD/hits.parquet' (FORMAT parquet, COMPACT true)`, verifies the table is non-empty, removes `hits.parquet`, and runs `sync`.
- `queries.sql` is identical to `postgresql/queries.sql` (standard PostgreSQL SQL dialect).
- `query` executes each query over TCP via `psql -h 127.0.0.1 -p 5432 -U postgres` and reports server+client timing from `\timing`.
- `data-size` reports the total on-disk bytes under `/var/lib/treedb`.
- `benchmark.sh` delegates directly to `../lib/benchmark-common.sh` (`download-hits-parquet-single`), including cold stop/drop-caches/start cycles, startup measurement, and the 10-connection concurrent QPS benchmark.
