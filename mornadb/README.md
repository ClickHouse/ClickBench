## Disclaimer

This entry runs the MornaDB server, `morna-db`, installed as a single node with
`--standalone`. It is loaded and queried with `psql` over its PostgreSQL
protocol port. Multi-node support is compiled into the binary but not used,
and there is no neural code.

The engine source is private. `./install` downloads a stripped Linux x86-64
release binary and checks its SHA-256 before using it. The data is loaded
with one `COPY hits FROM 'hits.parquet'`. No index is created, and no
settings were tuned.

MornaDB's SQL layer plans and runs queries with
[Apache DataFusion](https://datafusion.apache.org/). Clients reach it in two
ways, both of which access data in the cluster and its storage engine:

1. **PostgreSQL wire protocol:** as `psql` does in this benchmark.
2. **MornaWire:** MornaDB's gRPC API.

The open-source software in the binary and its licences are listed in
[THIRD-PARTY-NOTICES.md](https://github.com/MornaDB/ClickBench/releases/download/mornadb-0.1.0/THIRD-PARTY-NOTICES.md),
published with the release.

Besides the column data, the load keeps a summary per column for every
stored part: the null count, the minimum and the maximum, and for integer
columns an exact (128-bit) sum. Like zone maps, they let scans skip parts.
An aggregate over the whole table with no filter and no grouping
(`COUNT(*)`, `SUM`, `AVG`, `MIN`, `MAX`) is answered from these summaries
instead of a scan; in this benchmark that is Q1, Q3, Q4 and Q7. A sum of a
column plus a constant, `SUM(x + k)`, is rewritten as
`SUM(x) + k * COUNT(x)`, so Q30 is answered the same way. The summaries are
made for every table, not for this benchmark.

Licensed only for benchmark validation; not for production use. Copyright (c) 2026 Morna Digital Services, LLC (A Michigan Registered Company). All rights reserved.

---

The queries produce correct results and run to completion.

Here are the steps to kick off a run via ssh session after a git clone, from
the root of the repository:

```
cd mornadb
./benchmark.sh > log.txt 2>&1
```

The load time, data size and startup time will be in log.txt, and the raw
results will be in result.csv. `./make-json.sh c6a.4xlarge log.txt` turns
them into `results/<YYYYMMDD>/c6a.4xlarge.json`, the format expected for
files in the results folder.
