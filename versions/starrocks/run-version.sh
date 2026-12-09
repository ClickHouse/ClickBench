#!/usr/bin/env bash
# Benchmark one StarRocks version. Runs the official all-in-one image (FE+BE in one
# container), loads the prepared Parquet (see ../prepare-parquet.sh) with CREATE TABLE AS
# SELECT * FROM FILES(...), times every query via the server-side query profile, and writes
# results/<version>.json in the same shape as the ClickHouse runner.
#
#   ./run-version.sh <version> [image] [phase]
#
# version + image come from versions.tsv. Each dataset loads into its own database
# (bench_<ds>) because TPC-H and TPC-DS both define a `customer` table.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${HERE}/.." && pwd)"                      # versions/
PARQUET="${PARQUET:-${ROOT}/prepare-data/parquet}"
TRIES="${TRIES:-6}"                                    # 1 cold + 5 hot
QUERY_TIMEOUT="${QUERY_TIMEOUT:-120}"
# Loads (CTAS FROM FILES) on the biggest tables can crawl; cap them server-side too.
LOAD_TIMEOUT="${LOAD_TIMEOUT:-1200}"
LOAD_DATASETS="${LOAD_DATASETS:-hits ssb mgbench tpch tpcds coffeeshop ontime uk job taxi}"
QUERY_ORDER="mgbench ssb hits uk ontime taxi coffeeshop tpch tpcds job"

VERSION="${1:?usage: run-version.sh <version> [image] [phase]}"
IMAGE="${2:-}"
PHASE="${3:-all}"
[ -z "${IMAGE}" ] && IMAGE="$(awk -F'\t' -v v="${VERSION}" '$1==v{print $2}' "${HERE}/versions.tsv")"
[ -z "${IMAGE}" ] && { echo "no image for StarRocks ${VERSION} in versions.tsv" >&2; exit 1; }

CONTAINER="sr-${VERSION}"
CPARQUET="/parquet"                                    # where PARQUET is mounted in the container
# FILES() (read local Parquet) is missing on <3.1 (2.5/3.0). Those fall back to a typed
# CREATE TABLE + TSV Stream Load: parquet Stream Load isn't supported that far back, and CSV
# Stream Load mis-parses ClickHouse's QUOTED CSV (the enclose/trim options are newer). TSV is
# unquoted (loads correctly) and, unlike JSON Stream Load's 100 MB/batch cap, streams GB-scale
# files via the large CSV body limit -- the portable bulk-load alternative.
TSVDIR="${ROOT}/prepare-data/tsv"
DATA="${ROOT}/prepare-data/data"
CHL="${ROOT}/chlocal.sh"   # clickhouse-local, a data directory per invocation
USE_STREAM=0
USE_PROFILE=1               # 1: read server-side time from the query profile (3.1+); 0: wall clock
BASE_OVERHEAD=0             # measured docker-exec+connect overhead to subtract in wall-clock mode
OUT="${HERE}/results/${VERSION}.json"
LOAD_STATS="${HERE}/logs/${VERSION}.loadtimes.tsv"
mkdir -p "${HERE}/logs" "${HERE}/results"

# Dataset -> "table:parquet-basename ..." (same stems the ClickHouse runner uses).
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

# --- StarRocks client (mysql lives inside the image; talk to the FE over 127.0.0.1:9030) ---
M()  { docker exec -i "${CONTAINER}" mysql -h127.0.0.1 -P9030 -uroot -N "$@"; }        # no column names
Mq() { M -e "$1"; }                                                                    # one statement

drop_caches() { sync; echo 3 | sudo tee /proc/sys/vm/drop_caches >/dev/null 2>&1; }
db_of() { printf 'bench_%s' "$1"; }
parquet_uri() { printf 'file://%s/%s.parquet' "${CPARQUET}" "$1"; }

# Start the container (mounting the Parquet dir read-only) and wait for a live FE + BE.
start_server() {
    docker rm -f "${CONTAINER}" >/dev/null 2>&1
    echo "starting StarRocks ${VERSION} (${IMAGE})" >&2
    docker run -d --name "${CONTAINER}" -p 9030:9030 -p 8030:8030 -p 8040:8040 \
        -v "${PARQUET}:${CPARQUET}:ro" -v "${TSVDIR}:/tsv:ro" "${IMAGE}" >/dev/null || return 1
    local waited=0
    until Mq 'SELECT 1' >/dev/null 2>&1; do
        sleep 5; waited=$((waited + 5))
        [ "${waited}" -gt 300 ] && { echo "FE did not come up in 300s" >&2; return 1; }
    done
    waited=0
    until [ "$(Mq 'SHOW BACKENDS' 2>/dev/null | awk -F'\t' '{print $9}' | grep -c true)" -ge 1 ]; do
        sleep 5; waited=$((waited + 5))
        [ "${waited}" -gt 300 ] && { echo "BE did not register in 300s" >&2; return 1; }
    done
    echo "StarRocks up ($(Mq 'SELECT current_version()' 2>/dev/null | head -1))" >&2
}
stop_server() { docker rm -f "${CONTAINER}" >/dev/null 2>&1; }

# A heavy query can take the BE down (out of memory, or terminated by earlyoom, see
# ../cloud-init-db.sh.in). The BE process comes back by itself, but the FE keeps it in its
# blacklist ("Backend node not found. Check if any backend node is down. backend: [127.0.0.1
# alive: true inBlacklist: true]"), every later query fails the same way, and the rest of the
# run is lost to one query. When a query fails with that, restart the container (its data
# stays) and wait until a table of the dataset can be scanned again.
scan_ok() {
    local ds="$1" db pair table
    db="$(db_of "${ds}")"; pair="${TABLES[$ds]%% *}"; table="${pair%%:*}"
    [ "$(Mq "SELECT count(*) FROM (SELECT 1 AS x FROM ${db}.\`${table}\` LIMIT 1) t;" 2>/dev/null | tr -cd '0-9')" = 1 ]
}
revive_if_be_gone() {
    local ds="$1" out="$2" waited=0
    printf '%s' "${out}" | grep -qiE 'Backend node not found|backend node is down|inBlacklist' || return 0
    echo "StarRocks ${VERSION}: the BE is gone -- restarting the container" >&2
    if command -v journalctl >/dev/null 2>&1; then
        echo "--- earlyoom in the last 5 minutes:" >&2
        journalctl -t earlyoom --since '-5 min' --no-pager 2>/dev/null | grep -E 'sending|low memory' | tail -3 | cut -c1-300 >&2
    fi
    echo "--- memory: $(free -m 2>/dev/null | awk '/^Mem:/ {print "total " $2 " MB, used " $3 " MB, available " $7 " MB"}')" >&2
    docker restart "${CONTAINER}" >/dev/null 2>&1
    until scan_ok "${ds}"; do
        sleep 5; waited=$((waited + 5))
        if [ "${waited}" -gt 600 ]; then echo "StarRocks ${VERSION} did not come back in 600s" >&2; return 1; fi
    done
    echo "StarRocks ${VERSION} is back after ${waited}s" >&2
}

# StarRocks column DDL + a valid key column for a table's basename, from the Native schema.
# Emits "cols|key": unsigned ints widened to signed; FixedString/String -> STRING (VARCHAR max).
# Key = the first non-STRING column (STRING can't be a sort key); fallback to the first column.
sr_ddl() {
    "${CHL}" --query "DESCRIBE TABLE file('${DATA}/$1.native.zst', Native) FORMAT TSV" 2>/dev/null \
      | awk -F'\t' '{n=tolower($1); t=$2; gsub(/^Nullable\(/,"",t); sub(/\)$/,"",t);
          if (t ~ /^FixedString/ || t=="String") st="STRING";
          else if (t=="UInt8"||t=="Int8"||t=="Int16"||t=="UInt16") st="SMALLINT";
          else if (t=="UInt32"||t=="Int32") st="INT";
          else if (t=="UInt64"||t=="Int64") st="BIGINT";
          else if (t=="Float32") st="FLOAT"; else if (t=="Float64") st="DOUBLE";
          else if (t=="Date") st="DATE"; else if (t=="DateTime") st="DATETIME"; else st="STRING";
          cols = cols (NR>1?", ":"") "`" n "` " st;
          if (key=="" && st!="STRING") key=n; if (first=="") first=n }
        END { print cols "|" (key==""?first:key) }'
}

# Stream Load a TSV file into an (already-created) table via curl inside the container (the FE
# redirects to the BE's internal address, reachable only from inside). format:CSV with a TAB
# separator over unquoted TabSeparated data; \N is the null marker. Columns are positional (in
# the same order sr_ddl built the table). The tab must reach curl literally, so use $'\t'.
stream_load() {
    local db="$1" table="$2" tsv="$3"
    timeout -k 10 "$((LOAD_TIMEOUT + 60))" docker exec "${CONTAINER}" curl -s --max-time "${LOAD_TIMEOUT}" --location-trusted -u root: \
        -H "format:CSV" -H "column_separator:$(printf '\t')" -H "max_filter_ratio:0.01" -T "/tsv/${tsv}" \
        "http://127.0.0.1:8030/api/${db}/${table}/_stream_load" 2>&1
}

# Decide once whether this StarRocks version can read local Parquet via FILES(); if not,
# generate the TSV we'll need and load via Stream Load instead.
detect_files() {
    local out; out=$(Mq "DESC FILES('path'='$(parquet_uri uk_price_paid)','format'='parquet');" 2>&1)
    if printf '%s' "${out}" | grep -qiE 'ERROR|not found|no viable'; then
        USE_STREAM=1
        echo "StarRocks ${VERSION}: FILES() unavailable -> loading via TSV Stream Load" >&2
        local ds pair bases=""
        for ds in ${LOAD_DATASETS}; do
            [ -f "${HERE}/queries/${ds}.sql" ] || continue
            for pair in ${TABLES[$ds]}; do bases+=" ${pair##*:}"; done
        done
        TSV=1 PARQUET="${TSVDIR}" bash "${ROOT}/prepare-parquet.sh" ${bases} >&2 || true
    fi
}

# Load one dataset: a database per dataset. FILES() CTAS where supported, else typed table +
# Stream Load from CSV.
load_one_dataset() {
    local ds="$1" db pair table uri base out t0 ok=1 ddl key rc
    db="$(db_of "${ds}")"
    Mq "DROP DATABASE IF EXISTS ${db}; CREATE DATABASE ${db};" >/dev/null 2>&1
    t0=${SECONDS}
    for pair in ${TABLES[$ds]}; do
        table="${pair%%:*}"; base="${pair##*:}"; uri="$(parquet_uri "${base}")"
        if [ "${USE_STREAM}" = 1 ]; then
            echo "=== CREATE ${db}.${table} + TSV Stream Load ${base}.tsv ===" >&2
            ddl="$(sr_ddl "${base}")"; key="${ddl##*|}"; ddl="${ddl%|*}"
            out=$(Mq "CREATE TABLE ${db}.\`${table}\` (${ddl}) ENGINE=OLAP DUPLICATE KEY(\`${key}\`) DISTRIBUTED BY HASH(\`${key}\`) BUCKETS 8 PROPERTIES('replication_num'='1');" 2>&1)
            if printf '%s' "${out}" | grep -qE 'ERROR [0-9]+ \('; then
                echo "LOAD ${ds}.${table} CREATE FAILED: $(printf '%s' "${out}" | tr '\n' ' ' | cut -c1-160)" >&2; ok=0; continue
            fi
            out=$(stream_load "${db}" "${table}" "${base}.tsv")
            if ! printf '%s' "${out}" | grep -q '"Status": "Success"'; then
                echo "LOAD ${ds}.${table} STREAM FAILED: $(printf '%s' "${out}" | grep -oE '"(Status|Message)": "[^"]*"' | tr '\n' ' ' | cut -c1-160)" >&2; ok=0
            fi
        else
            echo "=== CREATE ${db}.${table} FROM ${base}.parquet ===" >&2
            out=$(timeout -k 10 "$((LOAD_TIMEOUT + 60))" docker exec -i "${CONTAINER}" mysql -h127.0.0.1 -P9030 -uroot -N --connect-timeout=30 \
                  -e "SET query_timeout=${LOAD_TIMEOUT}; CREATE TABLE ${db}.\`${table}\` AS SELECT * FROM FILES('path'='${uri}','format'='parquet');" 2>&1); rc=$?
            if [ "${rc}" -eq 124 ]; then
                echo "LOAD ${ds}.${table} TIMED OUT after ${LOAD_TIMEOUT}s -> dataset skipped" >&2; ok=0
            elif printf '%s' "${out}" | grep -qE 'ERROR [0-9]+ \('; then
                echo "LOAD ${ds}.${table} FAILED: $(printf '%s' "${out}" | tr '\n' ' ' | cut -c1-160)" >&2; ok=0
            fi
        fi
    done
    if [ "${ok}" = 1 ]; then
        printf '%s\t%s\t%s\n' "${ds}" "$((SECONDS - t0))" "$(sr_data_size "${db}")" >> "${LOAD_STATS}"
    fi
}

# On-disk data size of a database, in bytes. information_schema.tables.DATA_LENGTH is 0 until
# background compaction runs (so a freshly-loaded table reports 0); SHOW DATA reports the
# tablet size as of the last refresh of the tablet statistics (see emit_data_size_json). Its
# "Total" row is a human-readable size ("13.324 GB") -> bytes.
sr_data_size() {
    local db="$1"
    Mq "USE ${db}; SHOW DATA;" 2>/dev/null | awk -F'\t' '
        $1=="Total" { n=split($2, a, " "); v=a[1]+0; u=(n>1?a[2]:"B");
            m=1; if(u=="KB")m=1024; else if(u=="MB")m=1024^2; else if(u=="GB")m=1024^3;
                 else if(u=="TB")m=1024^4; else if(u=="PB")m=1024^5;
            printf "%d", v*m; found=1; exit }
        END { if(!found) print 0 }'
}

dataset_fully_loaded() {
    local ds="$1" db pair table cnt
    db="$(db_of "${ds}")"
    for pair in ${TABLES[$ds]}; do
        table="${pair%%:*}"
        cnt=$(Mq "SELECT count(*) FROM ${db}.\`${table}\`;" 2>/dev/null | tr -cd '0-9')
        [ -n "${cnt}" ] && [ "${cnt}" != "0" ] || return 1
    done
    return 0
}

null_row() { local i out="["; for i in $(seq 1 "${TRIES}"); do out+="null"; [ "${i}" -ne "${TRIES}" ] && out+=", "; done; echo "${out}]"; }

# Parse a StarRocks profile "Time" cell (e.g. "14ms", "1s234ms", "2s", "1m2s") to seconds.
time_to_sec() {
    awk -v t="$1" 'BEGIN{
        s=0; n=""
        for(i=1;i<=length(t);i++){c=substr(t,i,1)
            if(c ~ /[0-9.]/){n=n c}
            else{ if(c=="m" && substr(t,i+1,1)=="s"){s+=n/1000; i++}
                  else if(c=="s"){s+=n}
                  else if(c=="m"){s+=n*60}
                  else if(c=="h"){s+=n*3600}
                  n="" }
        }
        printf "%.3f", s
    }'
}

# Older StarRocks (2.5/3.0) has no SHOW PROFILELIST, so server-side profile timing is impossible
# there -> fall back to wall-clock timing. Probe once and measure the connect/exec baseline:
# the time of the statements that run_query sends around a query, with a trivial query.
detect_profile() {
    # Capture then grep (NOT `docker exec | grep`): under `set -o pipefail` the mysql error exit
    # would mask grep's match and leave USE_PROFILE=1. "not supported"/"Unknown" cover older msgs.
    local probe batch
    probe=$(docker exec -i "${CONTAINER}" mysql -h127.0.0.1 -P9030 -uroot -N -e "SHOW PROFILELIST LIMIT 1;" 2>&1)
    if grep -qiE 'ERROR [0-9]+ \(|syntax|not supported|unknown' <<<"${probe}"; then
        USE_PROFILE=0
        batch="SELECT 1;"
    else
        batch="SET enable_profile=true; SET query_timeout=${QUERY_TIMEOUT}; USE information_schema; SELECT 1; SELECT concat('__QID__:', last_query_id());"
    fi
    local j t0 t1 best=99
    for j in 1 2 3 4 5; do
        t0=$(date +%s.%N)
        docker exec -i "${CONTAINER}" mysql -h127.0.0.1 -P9030 -uroot -N -e "${batch}" >/dev/null 2>&1
        t1=$(date +%s.%N)
        best=$(awk -v a="${t0}" -v b="${t1}" -v m="${best}" 'BEGIN{d=b-a; print (d<m?d:m)}')
    done
    BASE_OVERHEAD="${best}"
    if [ "${USE_PROFILE}" = 0 ]; then
        echo "StarRocks ${VERSION}: no SHOW PROFILELIST -> wall-clock timing (baseline ${BASE_OVERHEAD}s)" >&2
    else
        echo "StarRocks ${VERSION}: timing from the query profile; wall clock (baseline ${BASE_OVERHEAD}s) for a query that leaves no profile" >&2
    fi
}

# The time of a query in the output of SHOW PROFILELIST (with the header line: no -N). The
# columns are found by their names, not by their positions: 4.2 put CustomQueryId before
# StartTime, and the third column, which was the time until then, became the start time --
# every query of 4.2 was reported as 0.000.
profile_time() {
    awk -F'\t' -v id="$1" '
        NR==1 { for (i = 1; i <= NF; i++) { if ($i == "QueryId") q = i; if ($i == "Time") c = i }; next }
        q && c && $q == id { print $c; exit }'
}

# Run one query TRIES times. Two timing methods:
#  - profile (3.1+): server-side execution time, robust to client/connect cost. Identify the row
#    by query_id (last_query_id()), NOT "SHOW PROFILELIST LIMIT 1": the list orders by StartTime at
#    1-second granularity, so the query ties with the batch's SET/USE statements and LIMIT 1 returned
#    a trivial ~2 ms row (this made 3.1/3.2 all report ~0). A freshly-run query isn't in the list
#    within its own session yet, so look it up from a SECOND connection (the gap lets it flush).
#    Some queries leave no profile: StarRocks answers them without executing a plan (a repeated
#    min/max over a column, a count over the whole table), so the query succeeds and its id is
#    not in the list, however long one waits. Such a run is timed by the wall clock, as below;
#    it is not a failed run.
#  - wall clock (2.5/3.0, no profile): elapsed around the query minus the measured connect baseline.
run_query() {
    local ds="$1" query="$2" label="${3:-query}" db i out qid t t0 t1 reals=()
    db="$(db_of "${ds}")"
    for i in $(seq 1 "${TRIES}"); do
        [ "${i}" = 1 ] && drop_caches
        # Server-side query_timeout aborts a hung query INSIDE StarRocks (a client-side `timeout`
        # only kills the docker-exec client -- the query keeps running and zombie queries pile up,
        # saturating the BE). The client-side timeout (with -k to SIGKILL) is a backstop, set a bit
        # longer than the server so the server fires first and we get a clean error -> null.
        if [ "${USE_PROFILE}" = 1 ]; then
            t0=$(date +%s.%N)
            out=$(timeout -k 10 "$((QUERY_TIMEOUT + 30))" docker exec -i "${CONTAINER}" mysql -h127.0.0.1 -P9030 -uroot -N --connect-timeout=30 \
                  -e "SET enable_profile=true; SET query_timeout=${QUERY_TIMEOUT}; USE ${db}; ${query}; SELECT concat('__QID__:', last_query_id());" 2>&1)
            t1=$(date +%s.%N)
            if printf '%s' "${out}" | grep -qE 'ERROR [0-9]+ \('; then
                echo "${label}: FAILED: $(printf '%s' "${out}" | tr '\n' ' ' | grep -oE 'ERROR [0-9].*' | head -1 | cut -c1-160)" >&2
                reals=(); revive_if_be_gone "${ds}" "${out}"; break
            fi
            qid=$(printf '%s' "${out}" | grep -oE '__QID__:[a-f0-9-]+' | head -1 | cut -d: -f2)
            t=$(docker exec -i "${CONTAINER}" mysql -h127.0.0.1 -P9030 -uroot -e "SHOW PROFILELIST LIMIT 100;" 2>/dev/null \
                  | profile_time "${qid}")
            if [ -n "${t}" ]; then
                reals+=("$(time_to_sec "${t}")")
            elif [ -n "${qid}" ]; then
                # The statement after the query ran, so the query completed; it left no profile.
                reals+=("$(awk -v a="${t0}" -v b="${t1}" -v o="${BASE_OVERHEAD}" 'BEGIN{d=b-a-o; if(d<0)d=0; printf "%.3f", d}')")
            else
                reals+=("null")
            fi
        else
            t0=$(date +%s.%N)
            out=$(timeout -k 10 "$((QUERY_TIMEOUT + 30))" docker exec -i "${CONTAINER}" mysql -h127.0.0.1 -P9030 -uroot -N --connect-timeout=30 -D "${db}" \
                  -e "SET query_timeout=${QUERY_TIMEOUT}; ${query};" 2>&1)
            t1=$(date +%s.%N)
            if printf '%s' "${out}" | grep -qE 'ERROR [0-9]+ \('; then
                echo "${label}: FAILED: $(printf '%s' "${out}" | tr '\n' ' ' | grep -oE 'ERROR [0-9].*' | head -1 | cut -c1-160)" >&2
                reals=(); revive_if_be_gone "${ds}" "${out}"; break
            fi
            reals+=("$(awk -v a="${t0}" -v b="${t1}" -v o="${BASE_OVERHEAD}" 'BEGIN{d=b-a-o; if(d<0)d=0; printf "%.3f", d}')")
        fi
    done
    if [ "${#reals[@]}" -eq 0 ]; then null_row; return; fi
    local res="["
    for i in $(seq 1 "${TRIES}"); do res+="${reals[$((i-1))]:-null}"; [ "${i}" -ne "${TRIES}" ] && res+=", "; done
    echo "${res}]"
}

actual_version() { Mq 'SELECT current_version()' 2>/dev/null | head -1; }
release_date()   { awk -F'\t' -v v="${VERSION}" '$1==v{print $3; exit}' "${HERE}/versions.tsv"; }

emit_load_time_json() {
    local loaded=" ${1:-} "
    [ -s "${LOAD_STATS}" ] && awk -F'\t' -v L="${loaded}" 'index(L," "$1" ")>0{s[$1]+=$2} END{printf "{"; for(d in s)printf "%s\"%s\": %s",(n++?", ":""),d,s[d]; printf "}"}' "${LOAD_STATS}" || printf '{}'
}
# The sizes of the loaded datasets. StarRocks refreshes what SHOW DATA reports only every few
# minutes (tablet_stat_update_interval_second, 300 by default), so right after a load it still
# says 0 -- which is what the results had. They are read when the result is written, after the
# queries, waiting for a refresh if one is still due (a run of a single small dataset).
emit_data_size_json() {
    local loaded="${1:-}" ds pending waited=0 first=1
    while :; do
        pending=0
        for ds in ${loaded}; do [ "$(sr_data_size "$(db_of "${ds}")")" = 0 ] && pending=1; done
        if [ "${pending}" = 0 ] || [ "${waited}" -ge 420 ]; then break; fi
        sleep 20; waited=$((waited + 20))
    done
    printf '{'
    for ds in ${loaded}; do
        [ "${first}" = 1 ] || printf ', '; first=0
        printf '"%s": %s' "${ds}" "$(sr_data_size "$(db_of "${ds}")")"
    done
    printf '}'
}

run_benchmark() {
    local ACTUAL RELEASE ds query qnum=0 row ds_loaded FULLY_LOADED=""
    ACTUAL="$(actual_version)"; RELEASE="$(release_date)"
    echo "benchmarking StarRocks ${VERSION} (reports ${ACTUAL:-unknown}, released ${RELEASE:-unknown})" >&2
    for ds in ${QUERY_ORDER}; do dataset_fully_loaded "${ds}" && FULLY_LOADED+=" ${ds}" \
        || echo "=== ${ds}: not fully loaded; skipping ===" >&2; done
    # The rows are collected first and the result is written after the queries, when the sizes
    # of the datasets are known (see emit_data_size_json).
    local rows="${HERE}/logs/${VERSION}.rows"; : > "${rows}"
    for ds in ${QUERY_ORDER}; do
        [ -f "${HERE}/queries/${ds}.sql" ] || continue
        case " ${FULLY_LOADED} " in *" ${ds} "*) ds_loaded=1 ;; *) ds_loaded=0 ;; esac
        while IFS= read -r query <&3; do
            [ -z "${query}" ] && continue
            query="${query%;}"; qnum=$((qnum + 1))
            if [ "${ds_loaded}" = 0 ]; then row="$(null_row)"
            else row="$(run_query "${ds}" "${query}" "q${qnum} [${ds}]")"; echo "q${qnum} [${ds}]: ${row}" >&2; fi
            printf '%s\n' "${row}" >> "${rows}"
        done 3< "${HERE}/queries/${ds}.sql"
    done
    {
        echo '{'
        echo "    \"system\": \"StarRocks\","
        echo "    \"version\": \"${VERSION}\","
        echo "    \"actual_version\": \"${ACTUAL}\","
        echo "    \"release_date\": \"${RELEASE}\","
        echo "    \"load_time\": $(emit_load_time_json "${FULLY_LOADED}"),"
        echo "    \"data_size\": $(emit_data_size_json "${FULLY_LOADED}"),"
        echo '    "result":'
        echo '    ['
        awk 'NR>1{printf ",\n"} {printf "%s", $0} END{if(NR) print ""}' "${rows}"
        echo '    ]'; echo '}'
    } > "${OUT}"
    rm -f "${rows}"
    echo "wrote ${OUT}" >&2; cat "${OUT}"
}

# ---- run ----
trap stop_server EXIT
# Generate any missing standard Parquet for the datasets we will load (idempotent).
bases=""
for ds in ${LOAD_DATASETS}; do
    [ -f "${HERE}/queries/${ds}.sql" ] || continue
    for pair in ${TABLES[$ds]}; do bases+=" ${pair##*:}"; done
done
PARQUET="${PARQUET}" bash "${ROOT}/prepare-parquet.sh" ${bases} >&2 || { echo "the conversion of the data failed" >&2; exit 1; }
# Create the JSON dir BEFORE start_server mounts it: Docker auto-creates a missing bind-mount
# source as root, which would then block the (non-root) JSON generation in detect_files.
mkdir -p "${TSVDIR}"
start_server || { echo "cannot start StarRocks ${VERSION}" >&2; exit 1; }
detect_files
detect_profile
: > "${LOAD_STATS}"
for ds in ${LOAD_DATASETS}; do
    [ -f "${HERE}/queries/${ds}.sql" ] || continue
    load_one_dataset "${ds}"
done
run_benchmark
