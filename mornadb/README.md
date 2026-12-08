## Disclaimer

This entry runs the MornaDB server, `morna-db`, installed as a single node with
`--standalone`. It is loaded and queried with `psql` over its PostgreSQL
protocol port. Multi-node support is compiled into the binary but not used,
and there is no neural code.

The engine source is private. `./install` downloads a stripped Linux x86-64
release binary and checks its SHA-256 before using it. The data is loaded
with one `COPY hits FROM 'hits.parquet'`. The table has no indexes, and no
settings were tuned.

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
