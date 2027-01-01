# Let the reader choose its worker count. The 6 GiB input cache is an
# upper bound. The reader can reduce it to leave room for query scratch.
unset KRUSTDB_THREADS
export KRUSTDB_COLUMN_CACHE_BYTES=6442450944
# Build the optional scan indexes during the timed import.
indexed=yes
