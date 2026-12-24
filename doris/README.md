[Apache Doris](https://doris.apache.org) is an easy-to-use, high performance and unified analytics database.   


## The load of 1 billion rows

Doris is not capable of loading 1 billion rows in a single `INSERT`. With the default settings, the statement fails with `MEM_LIMIT_EXCEEDED` at the limit of the load, the session variable `exec_mem_limit` (93.27 GB by default), on any machine: the memory of the load grows with the data. The dataset of one billion rows of the [randomized benchmark](../random/README.md) did not load on `c6a.metal` ([#4151](https://github.com/ClickHouse/ClickBench/issues/4151)).

As a workaround, `load` reads the files in groups of at most 16 GiB, a series of `INSERT`s, one per group, as `trino-iceberg/load` does. The original dataset (13.7 GiB) is a single group, so it is still loaded with a single `INSERT`.
