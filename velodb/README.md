# VeloDB

[VeloDB](https://www.velodb.io/) is the enterprise-grade distribution of
[Apache Doris](https://github.com/apache/doris). Distribution binaries were
hosted at `download.velodb.io`, which no longer allows public downloads
(`403 AccessDenied` for every object, seen on 2026-12-12), so `install` pulls the
same Apache Doris release tarball from the bucket of the Apache Doris
download page, `apache-doris-downloads.oss-accelerate.aliyuncs.com`.

## History

- Originally listed in ClickBench as **SelectDB** (the previous brand).
- The hosted SaaS at `selectdb.cloud` was discontinued (the domain now
  returns `404 Route Not Found` for every path).
- The company was renamed to **VeloDB** and the entry was renamed
  accordingly. Existing results are kept as-is under the new system
  name — the engine itself is the same Apache Doris distribution, so
  past numbers are still meaningful under the VeloDB brand.
