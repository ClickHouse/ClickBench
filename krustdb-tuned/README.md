# KrustDB (indexed)

This is the tuned companion to [KrustDB](../krustdb/). Run `./benchmark.sh` here on a fresh disposable Ubuntu 24.04 VM. Keep the two directories together. The shared hooks use the settings and output directory of the entry being run.

[settings.sh](settings.sh) requests up to 6 GiB of input cache and enables the importer's optional scan indexes. The reader can reduce the cache budget on small machines. Both entries use the same reference queries, compiler settings and automatic worker selection.

The importer orders local dictionaries by spelling and uses smaller compression blocks for sparse reads. It preserves the original row order. A common indexing policy selects representations from the column types and values.

- Range bounds and partition Bloom filters can rule out integer values. The reader checks remaining candidates against the source values.
- Equality indexes store per-row codes. During the timed load, the index builder records whether every ID in the domain occurs. Only a complete index with that guarantee can supply its domain size for an unfiltered full-column distinct count. The reader counts runtime-generated IDs again on every execution.
- The importer can encode repeated integers as runs, store sparse exceptions, and pack text occupancy bits and dictionary offset deltas. Three-byte sequence filters help prune substring searches. Possible matches still require an exact comparison.

The timed load includes index construction and the same [automatic column statistics](../krustdb/#automatic-column-statistics) as the default entry. All files count toward storage. Neither entry caches query results.
