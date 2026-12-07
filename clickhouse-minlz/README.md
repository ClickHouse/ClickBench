# ClickHouse (MinLZ)

An experiment: the [clickhouse](../clickhouse) entry with
[`MinLZ`](https://github.com/ClickHouse/ClickHouse/pull/137180) as the default
compression codec of `MergeTree` instead of the built-in defaults.

| Part | `clickhouse` | `clickhouse-minlz` |
|------|--------------|--------------------|
| below 100 MiB | `LZ4` | `MinLZ(4)` |
| 100 MiB and more | `ZSTD(3)` | `MinLZ(6)` |

The size is the one known when the part is written: the uncompressed size of
an inserted block, or the size of the source parts of a merge. The load
inserts blocks of about 200 MiB, so nearly all the data of the benchmark is
written with the codec of the second row.

The codecs are set with the `compression` section of the server configuration
(see `install`), not in the table definition. Everything else - the ClickHouse
build, the table, the queries, the load - is the same as in the `clickhouse`
entry.

`data-size` of both entries also runs `diagnostics`, which prints to the log
the build, the codecs of the parts with their sizes, the statistics and the
CPU profile of the load and of the merges, the counters of every run of every
query, and the CPU profile of four queries that it runs once more. It runs
outside of everything that is timed, after the queries and before the test of
concurrent queries.
