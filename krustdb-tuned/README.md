# KrustDB (indexed)

This is the tuned companion to [KrustDB](../krustdb/). Run `./benchmark.sh` here on a fresh disposable Ubuntu 24.04 VM. Keep the two directories together. The shared hooks use the settings and output directory of the entry being run.

[settings.sh](settings.sh) selects a 6 GiB decoded-input cache and enables the importer's optional scan indexes. Index construction is inside the timed load. Its files count toward data size. Both entries use the same reference queries, compiler settings and automatic worker selection.

The importer remaps large local dictionaries to cluster common prefixes, preserving all input rows and their positions. It uses smaller compression blocks for sparse reads. A common policy over all columns builds ranges, equality codes for text and selected repeated integers, and three-byte sequence filters on eligible text dictionaries. A possible substring match still requires an exact comparison. The indexes store no aggregates, predicates or query answers.
