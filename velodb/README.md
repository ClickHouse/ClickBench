# VeloDB

[VeloDB](https://www.velodb.io/) is the enterprise-grade distribution of
[Apache Doris](https://github.com/apache/doris). Distribution binaries were
hosted at `download.velodb.io`, which no longer allows public downloads
(`403 AccessDenied` for every object, seen on 2026-12-12), so `install` pulls the
same Apache Doris release tarball from the bucket of the Apache Doris
download page, `apache-doris-downloads.oss-accelerate.aliyuncs.com`.

## The load of a file over 100 GiB

Apache Doris is not capable of loading a file larger than 100 GiB with a stream
load: the BE refuses a request whose body is over `streaming_load_max_mb`
(102400 by default) with ``body size ... exceed BE's conf
`streaming_load_max_mb` ...``. The refusal comes with the HTTP status 200 and
`"Status": "Fail"` in the answer, and `load` did not check the answer.

The original dataset (`hits.tsv`, 75 GB) is under the limit, and `load` sends
it in one request. The dataset of one billion rows of the
[randomized benchmark](../random/README.md) (760 GB) is not: StarRocks has the
same limit and did not load a single row of it
([#4114](https://github.com/ClickHouse/ClickBench/issues/4114)).

As a workaround, the same as in [`starrocks/load`](../starrocks/load), `load`
sends a file over the limit in pieces of 25 GiB, cut at the ends of lines, one
stream load after another, and it fails unless every answer reports that the
data is loaded.

## History

- Originally listed in ClickBench as **SelectDB** (the previous brand).
- The hosted SaaS at `selectdb.cloud` was discontinued (the domain now
  returns `404 Route Not Found` for every path).
- The company was renamed to **VeloDB** and the entry was renamed
  accordingly. Existing results are kept as-is under the new system
  name — the engine itself is the same Apache Doris distribution, so
  past numbers are still meaningful under the VeloDB brand.
