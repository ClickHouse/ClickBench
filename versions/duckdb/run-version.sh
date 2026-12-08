#!/usr/bin/env bash
# Benchmark one DuckDB version. No Docker, no server: download that release's CLI binary,
# load the prepared Parquet (see ../prepare-parquet.sh) into a DuckDB database file, time
# every query, and write results/<version>.json in the same shape as the ClickHouse runner.
#
#   ./run-version.sh <version> [cli_url] [phase]
#
# version + cli_url come from versions.tsv (the URL of the CLI archive). Everything is local, so there
# is no load/bench split -- phase is accepted but only "all" is meaningful.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${HERE}/.." && pwd)"          # versions/
PARQUET="${PARQUET:-${ROOT}/prepare-data/parquet}"
TRIES="${TRIES:-6}"                        # 1 cold + 5 hot
QUERY_TIMEOUT="${QUERY_TIMEOUT:-120}"
# Cap each table's load: old DuckDB (<=0.5) can hang or crawl for hours loading the biggest
# Parquet (taxi is ~12 GB); without a cap one stuck load burns the whole per-version budget.
# A load that exceeds this is treated as failed (that dataset -> not loaded -> its queries null).
LOAD_TIMEOUT="${LOAD_TIMEOUT:-1200}"
LOAD_DATASETS="${LOAD_DATASETS:-hits ssb mgbench tpch tpcds coffeeshop ontime uk job taxi}"
QUERY_ORDER="mgbench ssb hits uk ontime taxi coffeeshop tpch tpcds job"

VERSION="${1:?usage: run-version.sh <version> [cli_url] [phase]}"
CLI_URL="${2:-}"
PHASE="${3:-all}"
[ -z "${CLI_URL}" ] && CLI_URL="$(awk -F'\t' -v v="${VERSION}" '$1==v{print $2}' "${HERE}/versions.tsv")"
[ -z "${CLI_URL}" ] && { echo "no CLI url for DuckDB ${VERSION} in versions.tsv" >&2; exit 1; }

# DuckDB 0.1.x's Parquet reader rejects REQUIRED (non-null) fields and only understands
# snappy/uncompressed, so 0.1.x loads a Nullable + snappy variant (prepare-parquet.sh
# NULLABLE=1, written to parquet-nullable/). It also surfaces DATE/TIMESTAMP columns as
# integers, so any date-function query errors out and becomes null -- non-date queries run.
# 0.2+ loads the DuckDB variant (parquet-duck): FixedString->String (fixed byte arrays read as
# BLOB otherwise, breaking substr/LIKE) and toValidUTF8 (read_parquet rejects the invalid UTF-8
# in the obfuscated hits strings). 0.1.x instead needs the Nullable+snappy variant (its reader
# rejects REQUIRED fields / non-snappy codecs and reads DATE as integer). Both auto-generated.
NULLABLE_PARQUET="${ROOT}/prepare-data/parquet-nullable"
DUCK_PARQUET="${ROOT}/prepare-data/parquet-duck"
CSVDIR="${ROOT}/prepare-data/csv"
DATA="${ROOT}/prepare-data/data"
CHL="${ROOT}/chlocal.sh"   # clickhouse-local, a data directory per invocation
# 0.1.0-0.1.8 (source-built, no Parquet reader at all) load via a typed table + COPY from CSV;
# 0.1.9 needs the Nullable+snappy Parquet; 0.2+ use the DuckDB (parquet-duck) variant.
case "${VERSION}" in
    0.1.9)  PARQUET="${NULLABLE_PARQUET}"; VARIANT=nullable ;;
    0.1.*)  VARIANT=csv ;;
    *)      PARQUET="${DUCK_PARQUET}";     VARIANT=duck ;;
esac

WORK="${HERE}/.duckdb"; mkdir -p "${WORK}" "${HERE}/logs" "${HERE}/results"
SSL_LIBS="${WORK}/ssl-compat"
BIN="${WORK}/duckdb-${VERSION}"
# One DB file per dataset: TPC-H and TPC-DS both have a `customer` table, so a single shared
# namespace would collide. Per-dataset files also work on every version without needing
# schema support. DBFILE is set to the current dataset's file before each load/query; for
# meta queries (version()) it stays :memory:. db_of gives a dataset's file path.
db_of() { printf '%s/db-%s-%s.duckdb' "${WORK}" "${VERSION}" "$1"; }
DBFILE=":memory:"
OUT="${HERE}/results/${VERSION}.json"

# Each dataset's tables -> the Parquet basename to load it from (same stems the ClickHouse
# runner uses, minus the extension). One table per parquet file.
declare -A TABLES=(
    [hits]="hits:hits"
    [ssb]="lineorder_flat:ssb"
    [mgbench]="logs1:mgbench1 logs2:mgbench2 logs3:mgbench3"
    [taxi]="trips:taxi"
    [tpch]="nation:tpch_nation region:tpch_region part:tpch_part supplier:tpch_supplier partsupp:tpch_partsupp customer:tpch_customer orders:tpch_orders lineitem:tpch_lineitem"
    [tpcds]="call_center:tpcds_call_center catalog_page:tpcds_catalog_page catalog_returns:tpcds_catalog_returns catalog_sales:tpcds_catalog_sales customer_address:tpcds_customer_address customer_demographics:tpcds_customer_demographics customer:tpcds_customer date_dim:tpcds_date_dim household_demographics:tpcds_household_demographics income_band:tpcds_income_band inventory:tpcds_inventory item:tpcds_item promotion:tpcds_promotion reason:tpcds_reason ship_mode:tpcds_ship_mode store_returns:tpcds_store_returns store_sales:tpcds_store_sales store:tpcds_store time_dim:tpcds_time_dim warehouse:tpcds_warehouse web_page:tpcds_web_page web_returns:tpcds_web_returns web_sales:tpcds_web_sales web_site:tpcds_web_site"
    [coffeeshop]="fact_sales:coffeeshop_fact_sales dim_locations:coffeeshop_dim_locations dim_products:coffeeshop_dim_products"
    [ontime]="ontime:ontime"
    [uk]="uk_price_paid:uk_price_paid"
    [job]="aka_name:job_aka_name aka_title:job_aka_title cast_info:job_cast_info char_name:job_char_name comp_cast_type:job_comp_cast_type company_name:job_company_name company_type:job_company_type complete_cast:job_complete_cast info_type:job_info_type keyword:job_keyword kind_type:job_kind_type link_type:job_link_type movie_companies:job_movie_companies movie_info:job_movie_info movie_info_idx:job_movie_info_idx movie_keyword:job_movie_keyword movie_link:job_movie_link name:job_name person_info:job_person_info role_type:job_role_type title:job_title"
)

LOAD_STATS="${HERE}/logs/${VERSION}.loadtimes.tsv"

# Early DuckDB dynamically links an old OpenSSL that modern distros (Ubuntu 24.04) no longer
# ship. Different releases need different sonames: <=0.8 want libssl.so.1.1 (Ubuntu 20.04's
# libssl1.1), while 0.2.5/0.2.6/0.3.0 want libssl.so.1.0.0 (Ubuntu 18.04's libssl1.0.0) -- if
# it's missing the binary won't even start ("error while loading shared libraries") and NOTHING
# loads. Provide BOTH on LD_LIBRARY_PATH. Best effort and cached; newer versions ignore them.
ensure_ssl_compat() {
    mkdir -p "${SSL_LIBS}"
    # OpenSSL 1.1 (Ubuntu 20.04)
    if [ ! -f "${SSL_LIBS}/libssl.so.1.1" ]; then
        local deb="${SSL_LIBS}/ssl11.deb" u
        for u in \
            "http://security.ubuntu.com/ubuntu/pool/main/o/openssl/libssl1.1_1.1.1f-1ubuntu2.24_amd64.deb" \
            "http://archive.ubuntu.com/ubuntu/pool/main/o/openssl/libssl1.1_1.1.1f-1ubuntu2_amd64.deb"; do
            curl -fsSL "${u}" -o "${deb}" 2>/dev/null && break
        done
        [ -f "${deb}" ] && ( cd "${SSL_LIBS}" && dpkg-deb -x ssl11.deb x 2>/dev/null \
            && cp x/usr/lib/x86_64-linux-gnu/lib{ssl,crypto}.so.1.1 . 2>/dev/null; rm -rf x ssl11.deb )
    fi
    # OpenSSL 1.0.0 (Ubuntu 18.04) -- for 0.2.5/0.2.6/0.3.0
    if [ ! -f "${SSL_LIBS}/libssl.so.1.0.0" ]; then
        local deb="${SSL_LIBS}/ssl10.deb" u
        for u in \
            "http://security.ubuntu.com/ubuntu/pool/main/o/openssl1.0/libssl1.0.0_1.0.2n-1ubuntu5.13_amd64.deb" \
            "http://archive.ubuntu.com/ubuntu/pool/main/o/openssl1.0/libssl1.0.0_1.0.2n-1ubuntu5_amd64.deb"; do
            curl -fsSL "${u}" -o "${deb}" 2>/dev/null && break
        done
        [ -f "${deb}" ] && ( cd "${SSL_LIBS}" && dpkg-deb -x ssl10.deb x 2>/dev/null \
            && find x -name 'libssl.so.1.0.0' -o -name 'libcrypto.so.1.0.0' | xargs -I{} cp {} . 2>/dev/null; rm -rf x ssl10.deb )
    fi
    export LD_LIBRARY_PATH="${SSL_LIBS}${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"
    return 0
}

# Obtain the CLI binary for this version (cached): build from source when versions.tsv marks
# it "source" (pre-0.1.9 have no published Linux binary), else download + unpack the release.
ensure_binary() {
    [ -x "${BIN}" ] && return 0
    if [ "${CLI_URL}" = source ]; then
        bash "${HERE}/build-from-source.sh" "${VERSION}" "${BIN}"; return $?
    fi
    # The releases up to 1.5 publish the CLI as duckdb_cli-linux-amd64.zip, the ones from 2.0
    # as duckdb-cli-linux-amd64.tar.gz; both hold the single binary `duckdb`.
    local archive="${WORK}/duckdb-${VERSION}.archive" dir="${WORK}/unpack-${VERSION}"
    echo "downloading DuckDB ${VERSION} CLI: ${CLI_URL}" >&2
    curl -fsSL "${CLI_URL}" -o "${archive}" || { echo "download failed" >&2; return 1; }
    rm -rf "${dir}"; mkdir -p "${dir}"
    case "${CLI_URL}" in
        *.tar.gz) tar -xzf "${archive}" -C "${dir}" ;;
        *.zip)    unzip -oq "${archive}" -d "${dir}" ;;
        *)        echo "unknown archive type: ${CLI_URL}" >&2; false ;;
    esac && mv "${dir}/duckdb" "${BIN}" || { echo "unpacking failed" >&2; return 1; }
    chmod +x "${BIN}"; rm -rf "${archive}" "${dir}"
    [ -x "${BIN}" ]
}

# All SQL goes over stdin -- works across every DuckDB CLI, including pre-0.3 releases that
# lack the `-c` flag. run_sql: run statement(s), return combined output. scalar: read one
# value cleanly (`.mode list` + no headers -> the bare value on the last non-empty line).
run_sql() { printf '%s\n' "$1" | "${BIN}" "${DBFILE}" 2>&1; }
scalar()  { printf '.mode list\n.headers off\n%s\n' "$1" | "${BIN}" "${DBFILE}" 2>/dev/null | grep -v '^$' | tail -1; }

drop_caches() { sync; echo 3 | sudo tee /proc/sys/vm/drop_caches >/dev/null 2>&1; }

parquet_of() { printf '%s/%s.parquet' "${PARQUET}" "$1"; }

# DuckDB column DDL for a table's basename, from the Native schema (unsigned ints widened to
# signed; FixedString/String -> VARCHAR) -- used by the CSV load path on pre-0.1.9 (no Parquet).
duckdb_ddl() {
    "${CHL}" --query "DESCRIBE TABLE file('${DATA}/$1.native.zst', Native) FORMAT TSV" 2>/dev/null \
      | awk -F'\t' '{n=tolower($1); t=$2; gsub(/^Nullable\(/,"",t); sub(/\)$/,"",t);
          if (t ~ /^FixedString/ || t=="String") dt="VARCHAR";
          else if (t=="UInt8"||t=="Int8"||t=="Int16"||t=="UInt16") dt="SMALLINT";
          else if (t=="UInt32"||t=="Int32") dt="INTEGER";
          else if (t=="UInt64"||t=="Int64") dt="BIGINT";
          else if (t=="Float32") dt="REAL"; else if (t=="Float64") dt="DOUBLE";
          else if (t=="Date") dt="DATE"; else if (t=="DateTime") dt="TIMESTAMP"; else dt="VARCHAR";
          printf "%s\"%s\" %s", (NR>1?", ":""), n, dt}'
}

# Load one dataset. Parquet CTAS (read_parquet) where supported; on pre-0.1.9 (no Parquet
# reader) a typed CREATE TABLE + COPY from CSV. CHECKPOINT after; record (dataset, s, bytes).
load_one_dataset() {
    local ds="$1" pair table pq base csv t0 before after ok=1
    DBFILE="$(db_of "${ds}")"; rm -f "${DBFILE}"
    before=0
    t0=${SECONDS}
    for pair in ${TABLES[$ds]}; do
        table="${pair%%:*}"; base="${pair##*:}"; pq="$(parquet_of "${base}")"
        local rc
        if [ "${VARIANT}" = csv ]; then
            csv="${CSVDIR}/${base}.csv"
            [ -f "${csv}" ] || { echo "SKIP ${ds}.${table}: ${csv} missing" >&2; ok=0; continue; }
            echo "=== CREATE ${ds}.${table} + COPY ${base}.csv ===" >&2
            out=$(printf '%s\n' "DROP TABLE IF EXISTS \"${table}\"; CREATE TABLE \"${table}\" ($(duckdb_ddl "${base}")); COPY \"${table}\" FROM '${csv}';" | timeout "${LOAD_TIMEOUT}" "${BIN}" "${DBFILE}" 2>&1); rc=$?
        else
            [ -f "${pq}" ] || { echo "SKIP ${ds}.${table}: ${pq} missing" >&2; ok=0; continue; }
            echo "=== CREATE ${ds}.${table} FROM ${pq##*/} ===" >&2
            out=$(printf '%s\n' "DROP TABLE IF EXISTS \"${table}\"; CREATE TABLE \"${table}\" AS SELECT * FROM read_parquet('${pq}');" | timeout "${LOAD_TIMEOUT}" "${BIN}" "${DBFILE}" 2>&1); rc=$?
        fi
        if [ "${rc}" -eq 124 ]; then
            echo "LOAD ${ds}.${table} TIMED OUT after ${LOAD_TIMEOUT}s -> dataset skipped" >&2; ok=0
        elif printf '%s' "${out}" | grep -q 'Error:'; then
            echo "LOAD ${ds}.${table} FAILED: $(printf '%s' "${out}" | tr '\n' ' ' | cut -c1-160)" >&2; ok=0
        fi
    done
    printf 'CHECKPOINT;\n' | timeout "${LOAD_TIMEOUT}" "${BIN}" "${DBFILE}" >/dev/null 2>&1
    after=$(stat -c%s "${DBFILE}" 2>/dev/null || echo 0)
    if [ "${ok}" = 1 ]; then
        printf '%s\t%s\t%s\n' "${ds}" "$((SECONDS - t0))" "$((after - before))" >> "${LOAD_STATS}"
    fi
}

# True if every table of the dataset exists and is non-empty.
dataset_fully_loaded() {
    local ds="$1" pair table cnt
    DBFILE="$(db_of "${ds}")"
    for pair in ${TABLES[$ds]}; do
        table="${pair%%:*}"
        cnt=$(scalar "SELECT count(*) FROM \"${table}\";" | tr -cd '0-9')
        [ -n "${cnt}" ] && [ "${cnt}" != "0" ] || return 1
    done
    return 0
}

null_row() { local i out="["; for i in $(seq 1 "${TRIES}"); do out+="null"; [ "${i}" -ne "${TRIES}" ] && out+=", "; done; echo "${out}]"; }

# Run one query TRIES times in a SINGLE DuckDB session (so the first run is cold -- fresh
# process + dropped OS cache -- and the rest are hot on the warm buffer pool). Parse the
# TRIES timings DuckDB prints with `.timer on` ("Run Time (s): real X"). A query that errors
# prints no timing for that run -> null.
run_query() {
    local query="$1" label="${2:-query}" i script out reals
    drop_caches
    script=".timer on"$'\n'
    for i in $(seq 1 "${TRIES}"); do script+="${query};"$'\n'; done
    out=$(printf '%s' "${script}" | timeout "${QUERY_TIMEOUT}" "${BIN}" "${DBFILE}" 2>&1)
    # A query that errors is unsupported -> null the whole row. The old (<=0.2) CLI still
    # prints "Run Time: real X" for a failed statement, so we must NOT trust those timings:
    # if any error surfaced, discard them all. (Deterministic queries either always run or
    # always fail, so one error means the query doesn't work on this version.)
    # Match DuckDB's actual error prefix ("Error:"), not the word "error" in result data.
    if printf '%s' "${out}" | grep -q 'Error:'; then
        echo "${label}: FAILED: $(printf '%s' "${out}" | tr '\n' ' ' | grep -oE 'Error:[^|]*' | head -1 | cut -c1-160)" >&2
        null_row; return
    fi
    mapfile -t reals < <(printf '%s' "${out}" | grep -oiE 'real[[:space:]]+[0-9.]+' | grep -oE '[0-9.]+')
    if [ "${#reals[@]}" -eq 0 ]; then
        echo "${label}: FAILED: (no timing)" >&2
    fi
    local res="["
    for i in $(seq 1 "${TRIES}"); do
        res+="${reals[$((i-1))]:-null}"; [ "${i}" -ne "${TRIES}" ] && res+=", "
    done
    echo "${res}]"
}

# version() exists from 0.2.x; 0.1.x lacks it -> fall back to the tag we were given.
actual_version() {
    local v; v="$(scalar "SELECT version();" | tr -d '"[:space:]')"
    case "${v}" in v[0-9]*) printf '%s' "${v}" ;; *) printf 'v%s' "${VERSION}" ;; esac
}
release_date()   { awk -F'\t' -v v="${VERSION}" '$1==v{print $3; exit}' "${HERE}/versions.tsv"; }

emit_load_time_json() {  # $1 = fully-loaded datasets
    local loaded=" ${1:-} "
    [ -s "${LOAD_STATS}" ] && awk -F'\t' -v L="${loaded}" 'index(L," "$1" ")>0{s[$1]+=$2} END{printf "{"; for(d in s)printf "%s\"%s\": %s",(n++?", ":""),d,s[d]; printf "}"}' "${LOAD_STATS}" || printf '{}'
}
emit_data_size_json() {  # $1 = fully-loaded datasets
    local loaded=" ${1:-} "
    [ -s "${LOAD_STATS}" ] && awk -F'\t' -v L="${loaded}" 'index(L," "$1" ")>0{s[$1]+=$3} END{printf "{"; for(d in s)printf "%s\"%s\": %s",(n++?", ":""),d,s[d]; printf "}"}' "${LOAD_STATS}" || printf '{}'
}

run_benchmark() {
    local ACTUAL RELEASE ds query FIRST=1 qnum=0 row ds_loaded FULLY_LOADED=""
    ACTUAL="$(actual_version)"; RELEASE="$(release_date)"
    echo "benchmarking DuckDB ${VERSION} (reports ${ACTUAL:-unknown}, released ${RELEASE:-unknown})" >&2
    for ds in ${QUERY_ORDER}; do dataset_fully_loaded "${ds}" && FULLY_LOADED+=" ${ds}" \
        || echo "=== ${ds}: not fully loaded; skipping ===" >&2; done
    {
        echo '{'
        echo "    \"system\": \"DuckDB\","
        echo "    \"version\": \"${VERSION}\","
        echo "    \"actual_version\": \"${ACTUAL}\","
        echo "    \"release_date\": \"${RELEASE}\","
        echo "    \"load_time\": $(emit_load_time_json "${FULLY_LOADED}"),"
        echo "    \"data_size\": $(emit_data_size_json "${FULLY_LOADED}"),"
        echo '    "result":'
        echo '    ['
        for ds in ${QUERY_ORDER}; do
            [ -f "${HERE}/queries/${ds}.sql" ] || continue   # only datasets with a query set (yet)
            case " ${FULLY_LOADED} " in *" ${ds} "*) ds_loaded=1 ;; *) ds_loaded=0 ;; esac
            DBFILE="$(db_of "${ds}")"
            while IFS= read -r query <&3; do
                [ -z "${query}" ] && continue
                query="${query%;}"; qnum=$((qnum + 1))
                if [ "${ds_loaded}" = 0 ]; then row="$(null_row)"
                else row="$(run_query "${query}" "q${qnum} [${ds}]")"; echo "q${qnum} [${ds}]: ${row}" >&2; fi
                [ "${FIRST}" = 0 ] && echo ','; FIRST=0
                printf '%s' "${row}"
            done 3< "${HERE}/queries/${ds}.sql"
        done
        echo; echo '    ]'; echo '}'
    } > "${OUT}"
    echo "wrote ${OUT}" >&2; cat "${OUT}"
}

# ---- run ----
ensure_ssl_compat
ensure_binary || { echo "cannot obtain DuckDB ${VERSION}" >&2; exit 1; }
rm -f "${WORK}"/db-"${VERSION}"-*.duckdb; : > "${LOAD_STATS}"
# Generate any missing Parquet for this version's variant (idempotent).
bases=""
for ds in ${LOAD_DATASETS}; do
    [ -f "${HERE}/queries/${ds}.sql" ] || continue
    for pair in ${TABLES[$ds]}; do bases+=" ${pair##*:}"; done
done
if [ "${VARIANT}" = nullable ]; then
    NULLABLE=1 PARQUET="${NULLABLE_PARQUET}" bash "${ROOT}/prepare-parquet.sh" ${bases} >&2 || { echo "the conversion of the data failed" >&2; exit 1; }
elif [ "${VARIANT}" = csv ]; then
    CSV=1 PARQUET="${CSVDIR}" bash "${ROOT}/prepare-parquet.sh" ${bases} >&2 || { echo "the conversion of the data failed" >&2; exit 1; }
else
    DUCK=1 PARQUET="${DUCK_PARQUET}" bash "${ROOT}/prepare-parquet.sh" ${bases} >&2 || { echo "the conversion of the data failed" >&2; exit 1; }
fi
for ds in ${LOAD_DATASETS}; do
    [ -f "${HERE}/queries/${ds}.sql" ] || continue     # only datasets we have queries for
    load_one_dataset "${ds}"
done
run_benchmark
