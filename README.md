# ClickBench: a Benchmark For Analytical Databases

https://benchmark.clickhouse.com/

[How to read the results](https://benchmark.clickhouse.com/guide/) · [Try your own SQL](https://benchmark.clickhouse.com/playground/)

Discussion on Hackernews: https://news.ycombinator.com/item?id=32084571

## Overview

This benchmark represents typical workload in the following areas: clickstream and traffic analysis, web analytics, machine-generated data, structured logs, and events data.
It covers the typical queries in ad-hoc analytics and real-time dashboards.

The dataset in this benchmark was obtained from the actual traffic recording of one of the world's largest web analytics platforms.
It is anonymized while keeping all the essential distributions of the data.
The set of queries was improvised to reflect realistic workloads (the queries are not directly from production).

## Goals

The main goals of this benchmark are:

### Reproducibility

The benchmark allows to reproduce every test result quickly in as little as 20 minutes (although some systems may take several hours) in a semi-automated way.
The test setup is documented and uses inexpensive cloud VMs.
The test process is documented in the form of a shell script, covering the installation of every system, loading of the data, running the workload, and collecting the result numbers.
The dataset is published and made available for download in multiple formats.

### Compatibility

The tables and queries use mostly standard SQL and require minimum or no adaptation for most SQL DBMS.
The dataset has been filtered to avoid difficulties with parsing and loading.

### Diversity

The benchmark process is easy enough to cover a wide range of systems, including:
- modern and historical self-managed OLAP DBMS,
- traditional OLTP DBMS (for comparison baseline),
- managed database-as-a-service offerings,
- as well as serverless cloud-native databases,
- some NoSQL databases,
- document databases,
- and specialized time-series databases

for reference, even if they don't specialize on the ClickBench workload.

### Realism

The dataset is derived from production data.
The realistic data distributions allow to evaluate compression, indices, codecs, custom data structures, etc., something which is not possible with most of the random dataset generators.
The workload consists of 43 queries and test the efficiency of full scan and filtered scan, as well as index lookups, and the main relational operations.
It can test various aspects of hardware as well: some queries require high storage throughput; some queries benefit from a large number of CPU cores, and some benefit from single-core speed; some queries benefit from high main memory bandwidth.

## Limitations

The limitations of this benchmark allow to reproduce it and include more systems in the comparison easily.
The benchmark represents only a subset of all possible workloads and scenarios.
While it aims to be as fair as possible, focusing on a specific subset of workloads may give an advantage to the systems that specialize in those workloads.

Note these limitations:

1. The dataset is a single flat table. This is different from classical data warehouses, which use a normalized star or snowflake data model. Therefore, classical data warehouses may have an unfair disadvantage in ClickHouse.

2. The table consists of exactly 99'997'497 records. This is rather small by modern standards but allows tests to be completed in reasonable time.

3. While the benchmark allows testing distributed systems, and it includes multi-node and serverless cloud-native setups, most of the results so far have been obtained on single node setups.

4. The benchmark runs its queries one after another and does not test workloads with concurrent queries, neither does it test for system capacity. Every query is run only a few times. This allows for some variability in the results.

5. Many setups and systems are different enough to make direct comparison tricky. For example, it is not possible to test the efficiency of storage used for in-memory databases, or the time of data loading for stateless query engines. The goal of the benchmark is to produce numbers. You need to interpret them by your own.

Tl;dr: *All Benchmarks Are ~~Bastards~~ Liars*.

## Rules and Contribution

### How To Add a New Result

To add a new entry, copy-paste one of the existing directories and edit the files accordingly:

- `benchmark.sh`: this is the main script which runs the benchmark on a fresh VM; Ubuntu 24.04 or newer should be used by default. For databases that can be installed locally, the script should be able to run in a fully automated manner so it can be used in the benchmark automation (cloud-init). It should output the results in the following format: - one or more lines `Load time: 1234` with the time in seconds; - a line `Data size: 1234567890` with the data size in bytes; the data size should include indexes and transaction logs if applicable; - 43 consecutive lines in the form of `[1.234, 5.678, 9.012],` for the runtimes of every query; - the output may include other lines with the logs, that are not used for the report. For managed databases, if the setup requires clicking in a UI, write a `README.md` instead.
- `check`, `data-size`, `install`, `load`, `query`, `start`, `stop`: These scripts perform sub-tasks during benchmarking, see `lib/benchmark-common.sh` for an overview.
- `template.json`: the name of the system, `proprietary`, `hardware`, `tuned`, `category` (see "System Categories" below; a new system starts as `enthusiast`), and `tags`. If the `query` script starts the system for every query and takes the time around the whole run, add `"query_time_includes_startup": "yes"` (see "Caching" below).
- `README.md`: contains comments and observations if needed. For managed databases, it can describe the setup procedure to be used instead of a shell script.
- `create.sql`: a CREATE TABLE statement. If it's a NoSQL system, another file like `wtf.json` can be used instead.
- `queries.sql`: contains 43 ClickBench queries to run;
- `run.sh`: a loop that running the queries; every query is run three times, see section "Caching" below for details.
- `results/`: put the .json files with the results for every hardware configuration into this directory, under a subdirectory named with the UTC date of the run (`results/YYYYMMDD/<machine>.json`). Each new run for an existing machine goes into a new dated subdirectory; older runs are kept for history. The website displays the latest dated copy of each `<system>/<machine>` pair. Please double-check that each file is valid JSON (e.g., no comma errors).

To introduce a new result for an existing system for a different hardware configuration, add a new file to `results/<YYYYMMDD>/`.

To introduce a new result for an existing system with a different usage scenario, either copy the whole directory and name it differently (e.g. `timescaledb`, `timescaledb-compression`) or add a new file under `results/<YYYYMMDD>/`.

`index.html` can be re-generated using `./generate-results.sh`.
The CI (GitHub Actions) does this automatically, this step is optional.

The shared driver (`lib/benchmark-common.sh`) runs a supplementary concurrent-QPS test (`BENCH_CONCURRENT_CONNECTIONS` workers for `BENCH_CONCURRENT_DURATION` seconds) after the main sweep. Single-process engines must set `BENCH_CONCURRENT_DURATION=0` in their `benchmark.sh` to skip it: each query forks a fresh full-machine process with no shared scheduler, so concurrent connections only oversubscribe RAM (and can OOM the run) instead of measuring throughput. Rule of thumb — skip when `./start` launches no shared server (the embedded CLIs and Spark variants); keep it for daemons and the in-process server wrappers (pandas/polars/`*-dataframe`), which share one process. See issue #946.

All tests were originally run on AWS c6a.4xlarge EC2 VMs with 500 GB gp2 disks.
With better automation, more EC2 machines were added later: c6a.2xlarge, c6a.metal, c8g.4xlarge, c6a.xlarge, c7a.metal-48xl, c6a.large, c8g.metal-48xl, and t3a.small.
These represent older and modern machines, and small / medium / large systems (CPU and main memory).

Please help us add more systems and run the benchmarks on more types of VMs.

### Installation And Fine-Tuning

The systems can be installed or used in any reasonable way: from a binary distribution, from a Docker container, from the package manager, or compiled - whatever is more natural and simple or gives better results.

It's better to use the default settings and avoid fine-tuning. Configuration changes can be applied if it is considered strictly necessary and documented.

Fine-tuning and optimization for the benchmark are not recommended but allowed.
In this case, add results for the vanilla configuration and tunes results separately (e.g. 'MyDatabase' and 'MyDatabase-tuned')

### Data Loading

The dataset is available as `CSV`, `TSV`, `JSONlines` and `Parquet` formats by the following links:

- https://datasets.clickhouse.com/hits_compatible/hits.csv.gz
- https://datasets.clickhouse.com/hits_compatible/hits.tsv.gz
- https://datasets.clickhouse.com/hits_compatible/hits.json.gz
- https://datasets.clickhouse.com/hits_compatible/hits.parquet

You can select the most optimal dataset format for your database at your discretion.

Additional sources for stateless table engines are provided:
- https://datasets.clickhouse.com/hits_compatible/athena/hits.parquet (the same parquet file in its own subdirectory)
- https://datasets.clickhouse.com/hits_compatible/athena_partitioned/hits_{0..99}.parquet (100 files)

The datasets are intentionally "dirty", e.g. the Parquet files have no proper logical data types and no bloom filter indexes.
This reflects the real-world nature of the benchmark better (also see https://github.com/ClickHouse/ClickBench/issues/7#issuecomment-3538940698).

To compare insertion times correctly, the dataset should be downloaded and decompressed before loading (if it's using external compression; the parquet file includes internal compression and can be loaded as is).
The dataset should be loaded as a single file in the most straightforward way.
Splitting the dataset for parallel loading is not recommended, as it will make comparisons more difficult.
Splitting the dataset is possible if the system cannot eat it as a whole due to limitations.

You should not wait for cool down after data loading or running OPTIMIZE / VACUUM before the main benchmark queries unless the database strictly requires this.

The used storage size can be measured without accounting for temporary data if there is temporary data that will be removed in the background.
Built-in introspection capabilities can be used to measure the storage size, or it can be measured by checking the used space in the filesystem.

### Iceberg

The entries in the `*-iceberg` directories are for systems that can write Apache Iceberg tables.
Such a system creates an Iceberg table through an Iceberg REST catalog in an S3-compatible object storage, writes the dataset into it with the default settings, and runs the queries over the table it has written.
Explicit optimization or compaction steps are not allowed unless the system does them automatically.
See [lib/iceberg/README.md](lib/iceberg/README.md) for the rules and the shared scripts.

### Indexing

The benchmark table has one index - the primary key.
The primary key is not necessary unique.
The index of the primary key can be clustered (table sorting) or non-clustered (additional datastructure, e.g. B-tree or hash-based index).

Manual creation of other indices is not recommended, although if a database creates additional indexes automatically, it is considered ok.

### Preaggregation

The creation of pre-aggregated tables or indices, projections, or materialized views is not recommended for the purpose of this benchmark.
Although you can add fine-tuned setup and results for reference, they will be out of competition.

If a system is of a "multidimensional OLAP" kind, and so is always or implicitly doing aggregations, it can be added for comparison.

### Caching

Each of the 43 queries is run three times.
We distinguish two cases:

1. Hot runs. This is the second and third run of each query. As the previous first run is supposed to populate all database and operating system caches, the two hot runs are expected to be the fastest runs overall.

2. Cold runs. This is the first run of each query. There are two sub-cases.

2.a) True cold runs. Before each first run of each query, all operating system caches (page cache) and database caches (e.g. buffer pools) are cleared. Some databases provide commands to clear internal caches. For fairness towards databases which do not offer such statements, it is _required_ to restart the database before the first run of each query. Databases which do not stick around as a background process between queries, e.g. [clickhouse-local](https://clickhouse.com/docs/operations/utilities/clickhouse-local), satisfy this requirement implicitly. It is still needed to clear the page cache before each first query to qualify as a true cold run.

2.b) Lukewarm cold runs. Compared to true cold runs, _only_ the operating system page cache is cleared before each first run of each query. This is what was historically considered as "cold run" in ClickBench, benefiting databases with extensive internal caching. Submissions that do not restart the database _must_ set tag "no-cold" in their result file. We encourage contributors to migrate submissions from lukewarm to true cold runs.

The restart before each first run takes time as well, and it is measured separately as the startup time. After the data is loaded, the shared driver (`lib/benchmark-common.sh`) starts the system three times, each time with the caches cleared, and records the median as `startup_time` in the result file. For a client-server system, it is the time from launching the server to its answer to the first check query. For a system that runs every query in a new process, it is the time from starting a process to the result of a trivial query. The value is `null` if it was not measured.

The website adds the startup time to the cold runs, so it must not be a part of the query times already. The `query` script of most systems that run every query in a new process reports the time measured by the system itself (the timer of its shell, or a timer in the script that starts after the system is loaded), which does not include the startup. If the script takes the time around the whole run instead (e.g. with `time` or `date` around the command), the query times include the startup, and the system's `template.json` must say so with `"query_time_includes_startup": "yes"` (the default is `"no"`). The field applies to all the results of the system.

General rules regarding caching:
- Query result caches should be disabled.
- Caching source data (e.g. buffer pools) is fine.
- Caches for intermediate data (e.g. hash tables) are generally okay, however if such caches are located near the end of the query
  execution pipeline, the effects are similar to query result caching and such caches should thus be disabled.

### Incomplete Results

Many systems cannot run the full benchmark suite successfully due to OOMs, crashes, or unsupported queries.
Partial results should be included nevertheless - simply place `null` for the missing numbers.

### Output Suppression

As an end-to-end benchmark, ClickBench submissions should measure back-to-back runtimes, i.e. the combined time

1. to send a query from the client (e.g. a native client tool, HTTP, etc.),
2. process the query on the server, and
3. send the query results back to the client.

Some databases provide means to format the query result as a very compact result, e.g. ClickHouse's `Null` output format ([documentation](https://clickhouse.com/docs/interfaces/formats/Null)).
This would effectively make step 3. free and is therefore disallowed.

### If The Results Cannot Be Published

Some vendors don't allow publishing benchmark results due to the infamous [DeWitt Clause](https://cube.dev/blog/dewitt-clause-or-can-you-benchmark-a-database).
Most of them still allow the use of the system for benchmarks.
In this case, please submit the full information about installation and reproduction, but without `results` directory.
A `.gitignore` file can be added to prevent accidental publishing.

We allow both open-source and proprietary systems in our benchmark, as well as managed services, even if registration, credit card, or salesperson call is required - you still can submit the testing description if you don't violate the TOS.

Please let us know if some results were published by mistake by opening an issue on GitHub.

### If a Mistake Or Misrepresentation Is Found

It is easy to accidentally misrepresent some systems.
While acting in good faith, the authors admit their lack of deep knowledge of most systems.
Please send a pull request to correct the mistakes.

### Results Usage And Scoreboards

The results can be used for comparison of various systems, but always take them with a grain of salt due to the vast amount of caveats and hidden details.
Always reference the original benchmark and this text.

We allow but do not encourage creating scoreboards from this benchmark or saying that one system is better (faster, cheaper, etc.) than another.

There is an online dashboard to navigate across benchmark results and present a summary report.
It allows filtering out some systems, setups, or queries.
For example, if you found some subset of the 43 queries are irrelevant, you can simply exclude them from the calculation and share the report without these queries.

You can select the summary metric from one of the following: "Cold Run", "Hot Run", "Load Time", "Data Size", and "Combined".
If you select the "Load Time" or "Data Size", the entries will be simply ordered from best to worst, and additionally, the ratio to the best non-zero result will be shown (the number of times one system is worse than the best system in this metric).
Load time can be zero for stateless query engines like `clickhouse-local` or `Amazon Athena`.

If you select "Cold Run" or "Hot Run", the aggregation across the queries is performed in the following way:

1. The first run for every query, plus the startup time of the system (see "Caching"), is considered a Cold Run. For the Hot Run, the smaller of the 2nd and 3rd runtime is used if both runs are successful, or null if some were unsuccessful.

The startup time is added, because a query sent to a system that is not running has to wait for it to start, and the system is restarted before the first run of every query. Nothing is added if the startup time was not measured, if the result has no true cold runs (tag "no-cold"), or if the query times of the system include the startup already (`"query_time_includes_startup": "yes"` in its `template.json`, see "Caching"). The startup time is also shown as a separate row of the detailed comparison.

2. For every query, find a system that demonstrated the best (fastest) query time and use it as a baseline.

This gives a reference point.
Alternatively, we can take a benchmark entry like "ClickHouse on c6a.metal" as a baseline and divide all query times by the baseline time.
This would be quite arbitrary and asymmetric.
Instead, we take the best result for every query separately.

3. For every query, if the result is present, calculate the ratio to the baseline, but add a constant 10ms to the nominator and denominator, so the formula will be: `(10ms + query_time) / (10ms + baseline_query_time)`. This formula gives a value >= 1, which is equal to 1 for the best benchmark entry on this query.

We are interested in relative query run times, not absolute.
The benchmark has a broad set of queries, and there can be queries that typically run in 100ms (e.g., for interactive dashboards) and some queries that typically run in a minute (e.g., complex ad-hoc queries).
And we want to treat these queries as equally important in the benchmark, that's why we need relative values.

The constant shift is needed to make the formula well-defined when query time approaches zero.
For example, some systems can get query results in 0 ms using table metadata lookup, and another in 10 ms by range scan.
But this should not be treated as the infinite advantage of one system over the other.
With the constant shift, we will treat it as only two times an advantage.

4. For every query, if the result is not present, substitute it with a "penalty" calculated as follows: take the maximum query runtime for this benchmark entry across other queries that have a result, but if it is less than 300 seconds, put it 300 seconds. Then multiply the value by 2. Then calculate the ratio as explained above.

For example, one system crashed while trying to run a query which can highlight the maturity, or lack of maturity, of a system. Or does not run a query due to limitations. If this system shows run times like 1..1000 sec. on other queries, we will substitute 2000 sec. instead of this missing result.

5. Take the geometric mean of the ratios across the queries. It will be the summary rating.

Why geometric mean? The ratios can only be naturally averaged in this way. Imagine there are two queries and two systems. The first system ran the first query in 1s and the second query in 20s. The second system ran the first query in 2s and the second query in 10s. So, the first system is two times faster on the first query and two times slower on the second query and vice-versa. The final score should be identical for these systems.

For the cold and hot query runtime metrics, the ratio is calculated for each of the 43 queries and then averaged with the geometric mean. It means that the best system might have a resulting ratio of more than 1, if it was worse in some queries. For example, the fastest system can be 1.5 times slower than a hypothetical ideal system that runs each of the 43 queries as fast as the fastest system for each particular query.

The "Combined" metric summarizes all the results as a weighted geometric mean with the following weights: load time: 10%, data size: 10%, cold runtime: 20%, hot runtime: 60%.

### System Categories

Every system is assigned a category, set by the `category` field of its `template.json` and applied to all of its results.
The dashboard has a "Category" selector; Enthusiast and Joke entries are hidden by default.
Selecting Production in it selects Elite as well, because every Elite system meets the Production requirements.

**Joke**:
- cheating on benchmarks.

**Enthusiast**:
- entry level, no requirements other than not cheating on benchmarks.

**Challenger**:
- has a website and documentation;
- has either a backing company or a public license for the publicly available code;
- has releases: has releases in the past year or the cloud is still available for self-service;
- supports both x86_64 and aarch64, or a managed offering;
- all queries succeed on at least one machine on both platforms or on a managed offering;
- changing benchmark queries or data does not lead to crashes and does not widen the performance gap to the baseline by more than ten times compared to ClickHouse (otherwise it indicates fine-tuning for the specific benchmark queries).

**Retired**:
- has no updates in the last year.

**Production**:
- implies all requirements for "Challenger";
- tuned results are excluded from consideration;
- all queries succeed on the largest machines and on small machines starting from c6a.large, or in the managed service;
- evidence of customers or users exists;
- changing benchmark queries does not lead to crashes or deadlocks;
- changing benchmark queries does not widen the performance gap to the baseline by more than two times compared to ClickHouse;
- durable storage, support for inserts into a non-empty table, support for concurrent queries;
- the project (company or the open code) exists for at least five years; this applies to the specific fork or specific product, if it is derivative.

**Elite**:
- implies all requirements for "Production";
- not more than 10 times worse than ClickHouse on all of the cold run, hot run, load time, data size, and concurrent QPS metrics;
- has a non-zero load time measured (concurrent QPS can be missing for now).

How the requirements that depend on the results are checked:
- the categories are assigned per directory (benchmark entry), so variants of the same product can be in different categories; for example, entries that query Parquet files or keep the data only in memory (tags `stateless`, `in-memory`, `dataframe`) have no durable storage with inserts and stop at Challenger;
- "all queries succeed" means every try of every query returned a result;
- for Production, the self-managed entry must have results on c6a.large and on a `metal` machine, and all queries must succeed on all machines except t3a.small;
- the requirements about changing benchmark queries or data (for Challenger and Production) are checked by the randomized benchmark (`random/`), which runs new random queries on new random data and compares the gap to ClickHouse on them with the gap on the standard queries on the same machine: see "Production requirements" in `random/README.md`;
- for Elite, self-managed entries are compared with ClickHouse on the same machine, managed services are compared with ClickHouse Cloud with the nearest total amount of memory (then the nearest number of nodes), or with the best ClickHouse Cloud result when the service has no size in memory; the best machine of the entry is taken for every metric, and concurrent QPS is not considered if it is not measured for the entry.

A system can move to another category when its results change, for example, after adding results on aarch64 or on small machines.
If you think that a system is in the wrong category, send a pull request with the change of its `template.json` and the explanation.

## History and Motivation

The benchmark was created in October 2013 to evaluate various DBMS to use for a web analytics system. It has been made by taking 1/50th of one week of production pageviews (a.k.a. "hits") data and taking the first one billion, one hundred million, and ten million records from it. It has been run on a 3-node cluster of Xeon E2650v2 with 128 GiB RAM, 8x6TB HDD in md-RAID-6, and 10 Gbit network in a private datacenter in Finland.

The following systems were tested in 2013: ClickHouse, MonetDB, InfiniDB, Infobright, LucidDB, Vertica, Hive and MySQL. To ensure fairness, the benchmark has been conducted by a person without ClickHouse experience. ClickHouse has been selected for production usage by the results of this benchmark.

The benchmark continued to be occasionally used privately until 2016 when the results were published with the ClickHouse release in open-source. While the results were made public, the datasets were not, as they contain customer data.

We needed to publish the dataset to facilitate open-source development and testing, but it was not possible to do it as is. In 2019, the `clickhouse-obfuscator` tool was introduced to anonymize the data, and the dataset was published. Read more about the challenge of data obfuscation [here](https://habr.com/en/company/yandex/blog/485096/).

More systems were included in the benchmark over time: Greenplum, MemSQL (now SingleStore), OmniSci (now HeavyAI), DuckDB, PostgreSQL, and TimescaleDB.

In [2021](https://clickhouse.com/blog/introducing-click-house-inc/) the original cluster for benchmark stopped being used, and we were unable to add new results without rerunning the old results on different hardware. Rerunning the old results appeared to be difficult: due to the natural churn of the software, the old step-by-step instructions become stale.

The original benchmark dataset included many details that were natural for ClickHouse and web analytics data but hard for other systems: unsigned integers (not supported by standard SQL), strings with zero bytes, fixed-length string data types, etc. Only ClickHouse was able to load the dataset as is, while most other databases required non-trivial adjustments to the data and queries.

The idea of the new benchmark is:
- normalize the dataset to a "common denominator", so it can be loaded to most of the systems without a hassle.
- normalize the queries to use only standard SQL - they will not use any advantages of ClickHouse but will be runnable on every system.
- ideally make it automated. At least make it simple - runnable by a short shell script that can be run by copy-pasting a few commands in the terminal, in the worst case.
- run everything on widely available cloud VMs and allow recording the results from various types of instances.

The benchmark is created and used by the ClickHouse team. It can be surprising, but we [did not perform](https://clickhouse.com/blog/clickhouse-over-the-years-with-benchmarks/) any specific optimizations in ClickHouse for the queries in the benchmark, which allowed us to keep some reasonable sense of fairness with respect to other systems.

Now the new benchmark is easy to use and the results for any system can be reproduced in around 20 minutes.

We also introduced the [Hardware Benchmark](https://benchmark.clickhouse.com/hardware/) for testing servers and VMs.

In 2026, [JSONBench](https://benchmark.clickhouse.com/json/), the benchmark of data analytics on JSON documents, moved into this repository as the [`json`](json/) directory, with the same automation as ClickBench.

Also in 2026, the [Time Series Benchmark](https://benchmark.clickhouse.com/timeseries/), comparing time-series ingest and PromQL across systems, moved into this repository as the [`timeseries`](timeseries/) directory.

See the [changelog](CHANGELOG.md) for more details.

## Systems Included

ClickBench provides [publicly available benchmark results for over 60 database management systems](https://benchmark.clickhouse.com/).

By default, all tests are run on c6a.4xlarge VM in AWS with 500 GB gp2.

In addition, there are also systems where the code to run the benchmark is provided, but the results cannot be published.
Currently, this includes

- Vertica
- kdb (KDB-X Community Edition)
- DolphinDB (the download is licensed under an evaluation agreement whose confidentiality clause covers "any information relating to the Evaluation Software")
- Deepgreen DB (the licence forbids disclosing "results of any benchmark tests related to the Software" without the vendor's written consent, and the vendor no longer exists)

Please help us add more systems and run the benchmarks on more types of VMs:

- [ ] Actian Vector
- [ ] Apache Ignite
- [ ] Apache Kudu
- [ ] Apache Kylin
- [ ] Azure Synapse
- [ ] Boilingdata
- [ ] CockroachDB Serverless
- [ ] Dremio (without publishing)
- [ ] Exasol
- [ ] Hydrolix
- [ ] LocustDB
- [ ] Manticore Search
- [ ] MS SQL Server with Column Store Index (without publishing)
- [ ] Planetscale (without publishing)
- [ ] Redshift Spectrum
- [ ] Seafowl
- [ ] ShitholeDB
- [ ] Sneller
- [ ] Starburst Galaxy
- [ ] TDEngine

The list above _may_ include systems that cannot run ClickBench for various limitations.
Systems that have been identified to have known limitations or issues and could not be benchmarked are:

- Cassandra (see [discussion](https://github.com/ClickHouse/ClickBench/issues/384))
- csvq (see [README](https://github.com/ClickHouse/ClickBench/tree/main/csvq))
- dsq (see [README](https://github.com/ClickHouse/ClickBench/tree/main/dsq))
- duckdb-go by YANGGMM (see [README](duckdb-go/README.md))
- Hydrolix (see [README](https://github.com/ClickHouse/ClickBench/tree/main/hydrolix))
- LoctusDB (see [README](https://github.com/ClickHouse/ClickBench/tree/main/locustdb))
- loup-duckdb (see [README](loup-duckdb/README.md))
- ScyllaDB (see [discussion](https://github.com/ClickHouse/ClickBench/issues/384))
- S3 select command in AWS (see [README](https://github.com/ClickHouse/ClickBench/tree/main/s3select))

## Bonus

You can run every system from ClickBench in the [online Playground](https://benchmark.clickhouse.com/playground/).

## Similar Projects

Many alternative benchmarks are applicable to OLAP DBMS with their own advantages and disadvantages.

### JSONBench

https://benchmark.clickhouse.com/json/, in the [`json`](json/) directory of this repository.

A benchmark for data analytics on JSON.

### Time Series Benchmark

https://benchmark.clickhouse.com/timeseries/, in the [`timeseries`](timeseries/) directory of this repository.

A benchmark for time-series ingest (Prometheus remote write) and PromQL queries.

### Brown University Mgbench

https://github.com/crottyan/mgbench

A new analytical benchmark for machine-generated log data. By Andrew Crottyan from Brown University.

Advantages:
- somewhat realistic dataset;
- a diverse set of queries;
- good coverage of systems;
- easy to reproduce;

Disadvantages:
- very small dataset size;
- favors in-memory databases;
- mostly abandoned.

### UC Berkeley AMPLab Big Data Benchmark

https://amplab.cs.berkeley.edu/benchmark/

Poor coverage of queries that are too simple. The benchmark is abandoned.

### Mark Litwinschik's NYC Taxi

https://tech.marksblogg.com/benchmarks.html

Advantages:
- real-world dataset;
- good coverage of systems; many unusual entries;
- contains a story for every benchmark entry;

Disadvantages:
- unreasonably small set of queries: 4 mostly trivial queries don't represent any realistic workload and are subjects for over-optimization;
- compares different systems on different hardware;
- many results are outdated;
- no automated or easy way to reproduce the results;
- while many results are performed independently of corporations or academia, some benchmark entries may have been sponsored;
- the dataset is not readily available for downloads: originally 1.1 billion records are used, while it's more than 4 billion records in 2022.

### Database-like ops Benchmark from h2o.ai

https://h2oai.github.io/db-benchmark/

A benchmark for data-frame libraries and embedded databases. Good coverage of data-frame libraries and a few full-featured DBMS as well.

### A benchmark for querying large JSON datasets

https://colab.research.google.com/github/dcmoura/spyql/blob/master/notebooks/json_benchmark.ipynb

A good benchmark for command-line tools for processing semistructured data. Can be used to test DBMS as well.

### Star Schema Benchmark

Pat O'Neil, Betty O'Neil, Xuedong Chen
https://www.cs.umb.edu/~poneil/StarSchemaB.PDF

It is a simplified version of TPC-H.

Advantages:
- well-specified;
- popular in academia;

Disadvantages:
- represents a classic data warehouse schema;
- database generator produces random distributions that are not realistic and the benchmark does not allow for the capture of differences in various optimizations that matter on real-world data;
- many research systems in academia targeting for this benchmark which makes many aspects of it exhausted;

### TPC-H

A benchmark suite from Transaction Processing Council - one of the oldest organizations specializing in DBMS benchmarks.

Advantages:
- well-specified;

Disadvantages:
- requires official certification;
- represents a classic data warehouse schema;
- database generator produces random distributions that are not realistic and the benchmark does not allow for the capture of differences in various optimizations that matter on real-world data;
- many systems are targeting this benchmark which makes many aspects of it exhausted;

### TPC-DS

More advanced than TPC-H, focused on complex ad-hoc queries. This also requires official certification.

Advantages:
- an extensive collection of complex queries.

Disadvantages:
- requires official certification;
- official results have only sparse coverage of systems;
- biased towards complex queries over many tables.

### Ontime

Introduced by Vadim Tkachenko from Percona [in 2009](https://www.percona.com/blog/2009/10/02/analyzing-air-traffic-performance-with-infobright-and-monetdb/).

Based on the US Bureau of Transportation Statistics open data.

Advantages:
- real-world dataset;

Disadvantages:
- not widely used;
- the set of queries is not standardized;
- the table contains too much redundancy;

### TSBS

Time Series Benchmark Suite. https://github.com/timescale/tsbs
Originally from InfluxDB, and supported by TimescaleDB.

Advantages:
- a benchmark for time-series scenarios;

Disadvantages:
- not applicable for scenarios with data analytics.

### Fair Database Benchmarks

https://github.com/db-benchmarks/db-benchmarks

A benchmark suite inspired by ClickHouse benchmarks.
Used mostly to compare search engines: Elasticsearch and Manticore.

### SciTS

https://arxiv.org/abs/2204.09795 or https://dl.acm.org/doi/10.1145/3538712.3538723
A new benchmark for time-series workloads.  
Tests both insertion and query speeds, as well as resource consumption.

Includes TimescaleDB, InfluxDB, PostgreSQL and ClickHouse.  
This benchmark is fully independent and [open-source](https://github.com/jalalmostafa/SciTS).

### STAC

https://www.stacresearch.com/

Disadvantages:
- requires a paid membership.

### More...

Please let me know if you know more well-defined, realistic, and reproducible benchmarks for analytical workloads.

In addition, I collect every benchmark that includes ClickHouse [here](https://github.com/ClickHouse/ClickHouse/issues/22398).

## Additional Outcomes

This benchmark can be used to collect the snippets for installation and data loading across a wide variety of DBMS. The usability and quality of the documentation can be compared. It has been used to improve the quality of the participants as demonstrated in [duckdb#3969](https://github.com/duckdb/duckdb/issues/3969), [timescaledb#4473](https://github.com/timescale/timescaledb/issues/4473), [mariadb-corporation#16](https://github.com/mariadb-corporation/mariadb-community-columnstore-docker/issues/16), [duckdb#3969](https://github.com/duckdb/duckdb/issues/3969), [questdb#2272](https://github.com/questdb/questdb/issues/2272), [crate#12654](https://github.com/crate/crate/issues/12654), [LocustDB#152](https://github.com/cswinter/LocustDB/issues/152), [databend#9738](https://github.com/datafuselabs/databend/pull/9738), [databend#9612](https://github.com/datafuselabs/databend/pull/9612), [databend#10226](https://github.com/datafuselabs/databend/pull/10226 ), [databend#10195](https://github.com/datafuselabs/databend/pull/10195), [databend#9978](https://github.com/datafuselabs/databend/pull/9978), [databend#9965](https://github.com/datafuselabs/databend/pull/9965), [databend#9809](https://github.com/datafuselabs/databend/pull/9809), [databend#9716](https://github.com/datafuselabs/databend/pull/9716), [databend#9600](https://github.com/datafuselabs/databend/pull/9600), [databend#9565](https://github.com/datafuselabs/databend/pull/9565), [orioledb#549](https://github.com/orioledb/orioledb/pull/549) etc.

### References and Citation

[Alexey Milovidov](https://github.com/alexey-milovidov), 2022.
