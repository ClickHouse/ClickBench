# Use the same generic indexing policy for every column. Reserve 6 GiB for decoded inputs.
unset KRUSTDB_THREADS
export KRUSTDB_COLUMN_CACHE_BYTES=6442450944
indexed=yes
