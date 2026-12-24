# MornaDB

[MornaDB] is a database for applications, analytics and AI, written in Rust. This
entry runs its server, `morna-db`, as a single node, and loads and queries it
with `psql` over the PostgreSQL wire protocol.

The SQL layer plans and runs queries with [Apache DataFusion][DataFusion]
55.2.0, including a modified copy of its `datafusion-physical-plan` crate. The
storage engine, a grouping pushdown and several optimizer rules are MornaDB's
own. For DataFusion by itself, see [`datafusion/`](../datafusion/).

The engine is closed source. `./install` downloads a release binary; see
[Licence](#licence) for what you may do with it. The open-source software in the
binary and its licences are listed in [THIRD-PARTY-NOTICES.md][notices].

[MornaDB]: https://github.com/MornaDB/mornadb-public
[DataFusion]: https://datafusion.apache.org/

## Run

```
cd mornadb
./benchmark.sh > log.txt 2>&1
```

`./install` downloads the Linux x86-64 binary of release 0.1.0, checks its
SHA-256 before using it, and installs `psql` if it is missing. The CPU needs
AVX2.

The load time, data size and startup time are in `log.txt`, and the query times
in `result.csv`. To turn them into a result file:

```
./make-json.sh c6a.4xlarge log.txt
```

This writes `results/<YYYYMMDD>/c6a.4xlarge.json`.

## Notes

- **Load.** `./load` creates the table and runs one
  `COPY hits FROM 'hits.parquet'`. It returns once the rows are committed to the
  write-ahead log. The table has no declared primary key and no declared
  indexes, and there is no `OPTIMIZE`, `VACUUM` or pause afterwards. By default,
  MornaDB gives such a table a hidden primary key, which decides which partition
  holds a row when a database is partitioned. That doesn't apply here, because
  this entry runs as one unpartitioned database on a single node.
- **Settings.** `./install` passes `--standalone`, which creates one database
  on one node. Multi-node support is compiled into the binary but not used.
  `./start` turns off the default limits on the size of a result
  (`--max-result-rows none --max-result-bytes none`), so that every query
  returns its full result. No performance setting is changed.
- **Cold and hot runs.** The server is restarted and the page cache dropped
  before the first try of each query. Tries 2 and 3 use the running server.
- **Time.** The reported time is `psql`'s `\timing`: from sending the statement
  to receiving the last row. Every try is a new connection.
- **Caches.** There is no result cache.
  - A plan cache, keyed by the text of the statement, holds the logical plan
    before optimization and the schemas of the tables it reads. It holds nothing
    computed from the data.
  - The server keeps some table data in memory between queries. Restarting it
    clears this, so cold runs start without it.
- **Column summaries.** The load keeps summaries of each column: the null count,
  the minimum, the maximum, a few flags and, for integer columns, an exact
  128-bit sum. Scans use them to skip data, like zone maps. They also answer
  some aggregates without reading rows, including:
  - `COUNT(*)`, `SUM`, `AVG`, `MIN` and `MAX` over a whole table, with no filter
    and no grouping. Here that is Q1, Q3, Q4 and Q7.
  - `SUM(x + k)`, which is rewritten as `SUM(x) + k * COUNT(x)`. Here that is
    Q30.

  Release 0.1.0 has no setting to turn these answers off.
- **Storage.** MornaDB's storage format is proprietary, and this README does not
  describe it in full. It is the same for every table and not specific to this
  benchmark.

## Queries

`queries.sql` is [`datafusion/queries.sql`](../datafusion/queries.sql) without
the quotes around identifiers, and with the date conversion written inline.

`COPY` keeps the types of the Parquet file, so `EventDate` is a day number and
`EventTime` is in epoch seconds. The DataFusion entry converts `EventDate` in a
view; here, Q7 and Q37-Q43 use `CAST(CAST(EventDate AS INTEGER) AS DATE)`
instead. Q43 also orders by the full `DATE_TRUNC` expression rather than by its
alias.

## Known issues

- **x86-64 only.** Release 0.1.0 has no ARM build, so there are no results for
  the `c8g` machines.
- **Q34 and Q35 fail on `c6a.large` (4 GB) and `t3a.small` (2 GB)**, where they
  run out of memory. Their results are `null`. The merging described below adds
  to the shortage.
- **`c6a.xlarge` (8 GB) is much slower than its size suggests.** The hot runs
  add up to 360 s, against 32 s on `c6a.2xlarge`.
- **On machines with 2 vCPUs, the server goes on merging small parts after
  `COPY` returns.** The load closes parts early when memory is short, and this
  merge isn't in the load time. With 16 vCPUs or more, there is no background
  work after the load.
- **A few queries fail in the concurrent test on some machines.** The error
  ratio is 0.051 on `c6a.large`, 0.002 on `c6a.metal` and 0.001 on
  `c7a.metal-48xl`. It is 0 on the others.

## Licence

Licensed only for benchmark validation; not for production use. Copyright (c) 2026 Morna Digital Services, LLC (A Michigan Registered Company). All rights reserved.

Anyone may run the binary, examine its behaviour and publish what they find,
including criticism. Disassembly and decompiling are not allowed. The full terms
are in [LICENSE-BINARY.md][licence].

### Third-party software

The binary includes 331 open-source Rust crates, four of them modified copies:
`datafusion-physical-plan`, `pgwire`, `raft` and `raft-proto`. See
[THIRD-PARTY-NOTICES.md][notices] for every crate's version, licence and source,
and for the licence texts. MornaDB's licence does not limit the rights those
licences give you.

[licence]: https://github.com/MornaDB/mornadb-public/blob/main/LICENSE-BINARY.md
[notices]: https://github.com/MornaDB/ClickBench/releases/download/mornadb-0.1.0/THIRD-PARTY-NOTICES.md
