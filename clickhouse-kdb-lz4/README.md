# ClickHouse (kdb+ splayed table, LZ4)

The same experiment as [`clickhouse-kdb`](../clickhouse-kdb), with one difference: the files of the table are compressed. `load` writes them with `INSERT INTO FUNCTION kdb('hits', SETTINGS compression_method = 'lz4') SELECT ...`, in the format of the compressed files of kdb+ (what `.z.zd` or `-19!` give): blocks of 128 KiB, compressed with the high-compression encoder of LZ4 at level 9, which is the default of the setting `compression_level`. The `INSERT` compresses in one thread, so the load takes much longer than the load of `clickhouse-kdb`. The queries are the same: `FROM kdb('hits')` finds out that the files are compressed.

The result of 2026-12-13 was measured with ClickHouse built from the commit 92cbed2e899c of the pull request. `install` is shared with `clickhouse-kdb` and now builds a later commit, 65696f652e82, which changes how the reader opens the files of the columns and reserves the memory of the strings; `clickhouse-kdb` was run again with it, and this entry was not.

No software of KX takes part in it.
