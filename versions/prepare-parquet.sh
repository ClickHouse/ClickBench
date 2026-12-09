#!/usr/bin/env bash
# Convert the prepared ClickHouse Native files (prepare-data/data/*.native.zst) to Parquet,
# so the other databases (DuckDB, StarRocks, CedarDB) load the SAME data as ClickHouse.
# Uses clickhouse-local, installed on the fly with the official one-liner (curl|sh), so this
# needs nothing preinstalled. Idempotent: skips files already converted.
#
#   ./prepare-parquet.sh                # convert every *.native.zst under DATA
#   ./prepare-parquet.sh hits uk        # only these basenames (native.zst stems)
#
# Variant modes (only one at a time), each writing to its own dir. Without a mode the files
# are those of StarRocks (prepare-data/parquet): the columns as they are, FixedString(N) as
# String (without the padding of zero bytes).
#   NULLABLE=1  every column Nullable + snappy (prepare-data/parquet-nullable) -- for DuckDB
#               0.1.x, whose reader rejects REQUIRED fields and non-snappy codecs.
#   CEDAR=1     FixedString(N)->String and UInt*->signed Int (prepare-data/parquet-cedar) --
#               for CedarDB, whose Parquet reader rejects char(N) and whose unsigned-int
#               aggregation overflows (round(avg(uint4))).
# Example: CEDAR=1 ./prepare-parquet.sh uk_price_paid
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${DATA:-${HERE}/prepare-data/data}"
NULLABLE="${NULLABLE:-}"
CEDAR="${CEDAR:-}"
DUCK="${DUCK:-}"
CSV="${CSV:-}"                 # plain CSV output (for Stream Load / COPY on engines/versions
                              # whose parquet reader is missing or broken); types come from the
                              # loader's table DDL, so the CSV data itself needs no type mapping.
TSV="${TSV:-}"                # TabSeparated output (unquoted, \N = null). The load fallback for
                              # StarRocks <3.1 (no FILES(), parquet Stream Load unsupported, and
                              # CSV Stream Load mis-parses ClickHouse's QUOTED CSV because the
                              # enclose/trim options are newer). TSV is unquoted so it loads, and
                              # unlike JSON Stream Load (100 MB/batch cap) it uses the large CSV
                              # body limit, so it handles the GB-scale datasets.
EXT="parquet"
if [ -n "${TSV}" ]; then
    PARQUET="${PARQUET:-${HERE}/prepare-data/tsv}"; EXT="tsv"
elif [ -n "${CSV}" ]; then
    PARQUET="${PARQUET:-${HERE}/prepare-data/csv}"; EXT="csv"
elif [ -n "${NULLABLE}" ]; then
    PARQUET="${PARQUET:-${HERE}/prepare-data/parquet-nullable}"
elif [ -n "${CEDAR}" ]; then
    PARQUET="${PARQUET:-${HERE}/prepare-data/parquet-cedar}"
elif [ -n "${DUCK}" ]; then
    PARQUET="${PARQUET:-${HERE}/prepare-data/parquet-duck}"
else
    PARQUET="${PARQUET:-${HERE}/prepare-data/parquet}"
fi
mkdir -p "${PARQUET}"

# clickhouse-local (cached under .chlocal); the standalone binary reads native.zst and writes
# Parquet directly.
CHL_DIR="${HERE}/.chlocal"
CHL="${CHL_DIR}/clickhouse"
if [ ! -x "${CHL}" ]; then
    mkdir -p "${CHL_DIR}"
    ( cd "${CHL_DIR}" && curl -fsSL https://clickhouse.com/ | sh ) >&2
fi
[ -x "${CHL}" ] || { echo "failed to install clickhouse-local at ${CHL}" >&2; exit 1; }
# Everything below runs it through chlocal.sh, which gives every invocation its own data
# directory, so that the parallel conversions do not wait for (or fail on) one shared directory.
CHLOCAL="${HERE}/chlocal.sh"
# The standalone binary self-decompresses in place on its FIRST run; trigger that once here,
# serially, so the parallel conversions below don't race on decompressing it (which corrupts
# the binary -> "Error happened during decompression" / "open: Is a directory").
"${CHLOCAL}" --query "SELECT 1" >/dev/null 2>&1 || true

# Which files: the given basenames, else everything present.
if [ "$#" -gt 0 ]; then
    files=(); for b in "$@"; do files+=("${DATA}/${b}.native.zst"); done
else
    files=("${DATA}"/*.native.zst)
fi

# Convert one Native file to the selected variant. Run in parallel (up to JOBS at a time);
# each clickhouse-local invocation is itself multi-threaded, so keep JOBS modest to bound peak
# RAM when several large files (ssb, taxi, coffeeshop) convert at once.
JOBS="${JOBS:-4}"
convert_one() {
    local f="$1" base out schema exprs
    [ -f "${f}" ] || { echo "SKIP (missing): ${f}" >&2; return; }
    base="$(basename "${f}" .native.zst)"
    out="${PARQUET}/${base}.${EXT}"
    [ -f "${out}" ] && { echo "skip ${base} (${EXT} exists)"; return; }
    echo "converting ${base}.native.zst -> ${base}.${EXT}${NULLABLE:+ (nullable+snappy)}${CEDAR:+ (cedar-typed)}${CSV:+ (csv)}"
    # tmp+mv so an interrupted run never leaves a half-written file that a later run skips.
    if [ -n "${TSV}" ]; then
        # TabSeparated: unquoted, \N for null, and \t/\n/\\ escaped inside fields (so the tab
        # separator and newline row terminator are never ambiguous). Columns are positional and
        # in DESCRIBE order -- the same order sr_ddl builds the table, so no name mapping needed.
        # FixedString as String, see the Parquet of StarRocks below.
        exprs="$("${CHLOCAL}" --query "DESCRIBE TABLE file('${f}', Native) FORMAT TSV" \
            | awk -F'\t' '{n=$1; t=$2;
                if (t ~ /FixedString/) printf "%sCAST(`%s` AS %s) AS `%s`", (NR>1?", ":""), n, (t ~ /^Nullable/ ? "Nullable(String)" : "String"), n;
                else printf "%s`%s`", (NR>1?", ":""), n}')"
        [ -n "${exprs}" ] || { echo "FAILED converting ${base}: no columns" >&2; return 1; }
        "${CHLOCAL}" --query "SELECT ${exprs} FROM file('${f}', Native) INTO OUTFILE '${out}.tmp' FORMAT TSV" \
            && mv "${out}.tmp" "${out}" \
            || { echo "FAILED converting ${base}" >&2; rm -f "${out}.tmp"; return 1; }
    elif [ -n "${CSV}" ] && [ -z "${CEDAR}" ]; then
        # NULL is an empty field without quotes, and an empty string is "": the query has
        # '\N', which is an empty string in a string literal of ClickHouse. The COPY of DuckDB
        # 0.1.x, the only reader of this variant, takes the empty field as NULL.
        "${CHLOCAL}" --query "SELECT * FROM file('${f}', Native) INTO OUTFILE '${out}.tmp' FORMAT CSV SETTINGS format_csv_null_representation='\\N'" \
            && mv "${out}.tmp" "${out}" \
            || { echo "FAILED converting ${base}" >&2; rm -f "${out}.tmp"; return 1; }
    elif [ -n "${NULLABLE}" ]; then
        # Wrap every column in Nullable (-> OPTIONAL fields) via a schema override on file(),
        # and force snappy -- the two things DuckDB 0.1.x's Parquet reader requires.
        schema="$("${CHLOCAL}" --query "DESCRIBE TABLE file('${f}', Native) FORMAT TSV" \
            | awk -F'\t' '{t=$2; gsub(/^Nullable\(/,"",t); sub(/\)$/,"",t); printf "%s`%s` Nullable(%s)", (NR>1?", ":""), $1, t}')"
        "${CHLOCAL}" --query "SELECT * FROM file('${f}', Native, '${schema}') INTO OUTFILE '${out}.tmp' FORMAT Parquet SETTINGS output_format_parquet_compression_method='snappy'" \
            && mv "${out}.tmp" "${out}" \
            || { echo "FAILED converting ${base}" >&2; rm -f "${out}.tmp"; return 1; }
    elif [ -n "${CEDAR}" ]; then
        # CedarDB: map FixedString(N)->String and unsigned ints to the next signed width (so
        # char(N) loads and round(avg(uint)) doesn't overflow), preserving Nullable. Column
        # names are lowercased because PostgreSQL folds unquoted identifiers to lower case
        # while the queries use CamelCase (e.g. ontime.Year, hits.WatchID).
        #
        # The columns are renamed and converted in the SELECT list. A structure given to file()
        # must not be used for it: the Native format finds the columns by name, so the renamed
        # ones (every column of hits, ssb and ontime) are not found in the file and are filled
        # with default values -- a table of the right size made of zeros and empty strings.
        # The strings are made valid UTF-8 (as for DuckDB) and lose their zero bytes: CedarDB
        # rejects a file with either ("invalid UTF-8 sequence '0xe0'", "invalid UTF-8 sequence
        # '0x00'": a text of PostgreSQL cannot hold a zero byte), and the strings of hits have both.
        exprs="$("${CHLOCAL}" --query "DESCRIBE TABLE file('${f}', Native) FORMAT TSV" \
            | awk -F'\t' '{n=$1; t=$2; nul=0;
                if (t ~ /^LowCardinality\(/) {sub(/^LowCardinality\(/,"",t); sub(/\)$/,"",t)}
                if (t ~ /^Nullable\(/) {nul=1; sub(/^Nullable\(/,"",t); sub(/\)$/,"",t)}
                if (t ~ /^FixedString/) t="String";
                else if (t=="UInt8") t="Int16"; else if (t=="UInt16") t="Int32";
                else if (t=="UInt32") t="Int64"; else if (t=="UInt64") t="Int64";
                str=(t=="String");
                if (nul) t="Nullable(" t ")";
                e="CAST(`" n "` AS " t ")";
                if (str) e="toValidUTF8(replaceAll(" e ", \047\\0\047, \047\047))";
                printf "%s%s AS `%s`", (NR>1?", ":""), e, tolower(n)}')"
        [ -n "${exprs}" ] || { echo "FAILED converting ${base}" >&2; return 1; }
        # With CSV=1 as well (the versions of CedarDB that cannot read Parquet) the same values
        # are written as CSV: its COPY refuses the same strings. NULL is written as \N, which
        # is what the COPY of the provider is told (NULL '\N'). The setting needs the backslash
        # twice in the query: '\N' in a string literal of ClickHouse is an empty string, and
        # with an empty field for NULL the COPY fails on every table that has a NULL in a
        # numeric column ("invalid characters for double precision").
        local fmt="FORMAT Parquet"
        [ -n "${CSV}" ] && fmt="FORMAT CSV SETTINGS format_csv_null_representation='\\\\N'"
        "${CHLOCAL}" --query "SELECT ${exprs} FROM file('${f}', Native) INTO OUTFILE '${out}.tmp' ${fmt}" \
            && mv "${out}.tmp" "${out}" \
            || { echo "FAILED converting ${base}" >&2; rm -f "${out}.tmp"; return 1; }
    elif [ -n "${DUCK}" ]; then
        # DuckDB: FixedString -> String (its Parquet reader surfaces fixed byte arrays as BLOB,
        # breaking substr/LIKE) and toValidUTF8 on all string columns (read_parquet rejects
        # invalid UTF-8, which the obfuscated hits strings contain). Column case preserved.
        exprs="$("${CHLOCAL}" --query "DESCRIBE TABLE file('${f}', Native) FORMAT TSV" \
            | awk -F'\t' '{n=$1; t=$2;
                if (t ~ /String/) printf "%stoValidUTF8(CAST(`%s` AS String)) AS `%s`", (NR>1?", ":""), n, n;
                else printf "%s`%s`", (NR>1?", ":""), n}')"
        "${CHLOCAL}" --query "SELECT ${exprs} FROM file('${f}', Native) INTO OUTFILE '${out}.tmp' FORMAT Parquet" \
            && mv "${out}.tmp" "${out}" \
            || { echo "FAILED converting ${base}" >&2; rm -f "${out}.tmp"; return 1; }
    else
        # The Parquet of StarRocks: FixedString -> String. A FixedString(N) is a byte array of
        # N bytes in Parquet, the value padded with zero bytes. StarRocks up to 4.1 reads it
        # as VARCHAR with the padding, so `Origin = 'DFW'` matched no row ('DFW\0\0'), and
        # 4.2 reads it as VARBINARY, which it does not compare, cast or group by. The cast
        # to String cuts the padding, as in the variants of DuckDB and CedarDB.
        exprs="$("${CHLOCAL}" --query "DESCRIBE TABLE file('${f}', Native) FORMAT TSV" \
            | awk -F'\t' '{n=$1; t=$2;
                if (t ~ /FixedString/) printf "%sCAST(`%s` AS %s) AS `%s`", (NR>1?", ":""), n, (t ~ /^Nullable/ ? "Nullable(String)" : "String"), n;
                else printf "%s`%s`", (NR>1?", ":""), n}')"
        [ -n "${exprs}" ] || { echo "FAILED converting ${base}: no columns" >&2; return 1; }
        "${CHLOCAL}" --query "SELECT ${exprs} FROM file('${f}', Native) INTO OUTFILE '${out}.tmp' FORMAT Parquet" \
            && mv "${out}.tmp" "${out}" \
            || { echo "FAILED converting ${base}" >&2; rm -f "${out}.tmp"; return 1; }
    fi
}
export -f convert_one
export CHLOCAL PARQUET EXT NULLABLE CEDAR DUCK CSV TSV

# Convert all selected files in parallel (JOBS at a time), then report. The exit status tells
# if a conversion failed: the caller must not go on to benchmark a system on partial data.
printf '%s\n' "${files[@]}" | xargs -r -P "${JOBS}" -I{} bash -c 'convert_one "$1"' _ {}
status=$?
echo "${EXT} files in ${PARQUET}: $(ls "${PARQUET}"/*."${EXT}" 2>/dev/null | wc -l)"
exit "${status}"
