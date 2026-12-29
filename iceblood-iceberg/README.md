# iceblood

[iceblood](https://github.com/nicosuave/iceblood) is a SQL engine for Apache Iceberg and Parquet written in Blood. The entry installs its latest release and runs it with the default settings.

`iceblood` writes the table with one `INSERT` through the REST catalog (see [lib/iceberg](../lib/iceberg/README.md)), and `iceblood serve` runs the queries. The server keeps data read from the storage in memory (up to a quarter of the RAM by default), and has no cache of query results.

If several clients send the same query text at the same time, `iceblood serve` (0.3.0 and newer) runs it once and gives all of them the answer. This is its default behavior and can happen in the concurrent-QPS test. Results aren't cached: a query that is sent after the answer runs again.
