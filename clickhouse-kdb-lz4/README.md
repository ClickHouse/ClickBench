# ClickHouse (kdb+ splayed table, LZ4)

The same experiment as [`clickhouse-kdb`](../clickhouse-kdb), with one difference: the files of the table are compressed. `load` writes them with `INSERT INTO FUNCTION kdb('hits', SETTINGS compression_method = 'lz4') SELECT ...`, in the format of the compressed files of kdb+ (what `.z.zd` or `-19!` give): LZ4 in blocks of 128 KiB. The queries are the same: `FROM kdb('hits')` finds out that the files are compressed.

No software of KX takes part in it.
