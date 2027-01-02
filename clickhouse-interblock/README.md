# ClickHouse (InterBlock 16x32)

This entry evaluates an experimental ClickHouse fork, not the official build.
The [release manifest](release) pins the [Linux x86_64 binary](https://github.com/KaurkerDevourer/ClickHouse/releases/tag/interblock-v1.0)
to its SHA-256. The [source](https://github.com/KaurkerDevourer/ClickHouse/tree/ddff58a1b517f41781e6ca2ac89e2f05a2724702)
is based on [ClickHouse 3ef6302825](https://github.com/ClickHouse/ClickHouse/commit/3ef6302825a12a0fbbc9e5f1e8ed72455d5255c4).

The only schema change from `clickhouse/` is the explicit
`CustomInterBlockDelta32ZigZagL16` codec on all 19 `INTEGER` and 3
`TIMESTAMP` columns. A session setting enables the codec at table creation.

Each group consists of 16 independent chains of 32 consecutive values.
Following [FastLanes](https://www.vldb.org/pvldb/vol16/p2132-afroozeh.pdf),
the layout places the same step of each chain side by side so the compiler
can vectorize delta decoding across chains. The codec stores 16 bases and
bit-packs ZigZag deltas at a common width. It stores a group verbatim when
packing would not save space, and copies partial groups as-is.

There are no selection masks, new indexes, projections or query rewrites.
Storage uses a private codec byte; use a fresh, disposable VM, not production
data or an existing ClickHouse installation.

Run `./benchmark.sh` from this directory. The standard ClickHouse scripts
handle the dataset, load, server lifecycle, size measurement, SQL, query
timing and concurrency. The experimental binary replaces the standard
download; the standard server configuration is applied after installation.
