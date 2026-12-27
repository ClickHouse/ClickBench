# PintailDB

[PintailDB](https://github.com/pintaildb/pintaildb) reads the single Hits Parquet file directly. Run `./benchmark.sh`
on Linux x86-64 or ARM64. The installer verifies the upstream v0.2.5 binary.

Each timed invocation includes CLI startup and result output. The SQL uses
`EventDate` in days since the Unix epoch and `EventTime` in seconds.
