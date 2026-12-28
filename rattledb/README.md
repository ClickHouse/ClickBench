# rattleDB

[rattleDB](https://github.com/Dampish0/rattledb) is a PostgreSQL-compatible
server written in Rattle. Run `./benchmark.sh` from this directory on a
dedicated Linux x86-64 machine. The script verifies the SHA-256 checksum of
the [0.5.1-alpha release](https://github.com/Dampish0/rattledb/releases/tag/v0.5.1-alpha)
and starts `rattled` on `127.0.0.1:55432`. The server trusts local connections.

The benchmark uses ClickBench's [PostgreSQL schema](../postgresql/create.sql)
and [43 queries](../postgresql/queries.sql) unchanged. One server-side `COPY`
loads `hits.tsv`. The loader checks the row count reported by `COPY` before
removing the input. The reported size includes the heap and write-ahead log
in `.clickbench/data`.

The shared driver restarts the server and drops the page cache before each
cold run. `psql` measures the time from sending the statement through receiving
the result with `\timing`. Server startup is measured separately.

The EC2 launcher allows 24 hours for this entry. The uncompressed heap is
larger than RAM on `c6a.4xlarge`, so repeated scans can read from disk even
on the second and third runs.
