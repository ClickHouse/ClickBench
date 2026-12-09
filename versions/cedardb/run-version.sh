#!/usr/bin/env bash
# Benchmark one CedarDB version. Runs the official image (PostgreSQL wire protocol), loads
# the prepared Parquet (see ../prepare-parquet.sh) with CREATE TABLE AS SELECT * FROM
# '<file>.parquet', times every query with psql's \timing, and writes results/<version>.json
# in the same shape as the ClickHouse runner.
#
#   ./run-version.sh <version> [image] [phase]
#
# version + image come from versions.tsv. Each dataset loads into its own schema because
# TPC-H and TPC-DS both define a `customer` table. psql is not required on the host: it runs
# from a small postgres client image over the host network.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${HERE}/.." && pwd)"                      # versions/
# CedarDB reads a dedicated Parquet variant (FixedString->String, UInt*->signed Int): its
# reader rejects char(N) and its unsigned aggregation overflows. Auto-generated below.
PARQUET="${PARQUET:-${ROOT}/prepare-data/parquet-cedar}"
# Older CedarDB versions can't read Parquet at all ("handling parquet files is not supported
# yet"); for those we fall back to typed CREATE TABLE + COPY FROM a plain CSV.
CSVDIR="${ROOT}/prepare-data/csv"
DATA="${ROOT}/prepare-data/data"
CHL="${ROOT}/chlocal.sh"   # clickhouse-local, a data directory per invocation
USE_CSV=0                       # set by detect_parquet(): 1 => load via CSV instead of Parquet
TRIES="${TRIES:-6}"                                    # 1 cold + 5 hot
QUERY_TIMEOUT="${QUERY_TIMEOUT:-120}"
LOAD_TIMEOUT="${LOAD_TIMEOUT:-1200}"                   # per-table load cap (server-side + client backstop)
# The same cap for the versions that load everything from CSV with COPY, which is several
# times slower than the load from Parquet: 100 million rows of hits take 18 minutes, and
# ssb, taxi and coffeeshop did not fit into 1200 s.
CSV_LOAD_TIMEOUT="${CSV_LOAD_TIMEOUT:-5400}"
SHUTDOWN_WAIT="${SHUTDOWN_WAIT:-300}"                  # for a terminated server to exit, before it is started again
RECOVERY_WAIT="${RECOVERY_WAIT:-900}"                  # for a restarted server to answer, with its data
MAX_RELOADS="${MAX_RELOADS:-2}"                        # of one dataset, after the server was recreated empty
LOAD_DATASETS="${LOAD_DATASETS:-hits ssb mgbench tpch tpcds coffeeshop ontime uk job taxi}"
QUERY_ORDER="mgbench ssb hits uk ontime taxi coffeeshop tpch tpcds job"
PSQL_IMAGE="${PSQL_IMAGE:-postgres:16-alpine}"

VERSION="${1:?usage: run-version.sh <version> [image] [phase]}"
IMAGE="${2:-}"
PHASE="${3:-all}"
[ -z "${IMAGE}" ] && IMAGE="$(awk -F'\t' -v v="${VERSION}" '$1==v{print $2}' "${HERE}/versions.tsv")"
[ -z "${IMAGE}" ] && { echo "no image for CedarDB ${VERSION} in versions.tsv" >&2; exit 1; }

CONTAINER="cedar-${VERSION}"
CPARQUET="/parquet"                                    # where PARQUET is mounted in the container
# The newer versions refuse a weak password at startup ("password does not satisfy security
# requirements": at least 8 characters with an uppercase and a lowercase letter, a digit and a
# special character) and the container exits. It only guards a throwaway benchmark machine.
PASSWORD="Versions-Benchmark-1"
# The user and the database; start_server() changes them for the image that cannot set up
# the default ones.
DBUSER=postgres
DBNAME=postgres
SERVER_ENV=""
OUT="${HERE}/results/${VERSION}.json"
LOAD_STATS="${HERE}/logs/${VERSION}.loadtimes.tsv"
DATA_LOST="${HERE}/logs/${VERSION}.data-lost"         # see ensure_up
mkdir -p "${HERE}/logs" "${HERE}/results"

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

# psql over the host network from a throwaway client container (host needs no psql). -q reads
# a script from stdin. PG() runs one statement, tuples-only; PGscript() pipes a full script.
PG()       { docker run --rm -i --network host -e PGPASSWORD="${PASSWORD}" "${PSQL_IMAGE}" \
                psql -h127.0.0.1 -p5432 -U "${DBUSER}" -d "${DBNAME}" -v ON_ERROR_STOP=0 -tAc "$1" 2>&1; }
PGscript() { docker run --rm -i --network host -e PGPASSWORD="${PASSWORD}" "${PSQL_IMAGE}" \
                psql -h127.0.0.1 -p5432 -U "${DBUSER}" -d "${DBNAME}" 2>&1; }
# PGload: a load statement bounded server-side (statement_timeout) and by a client backstop, so a
# stuck load can't hang the whole run. A timed-out load emits "ERROR: canceled" (server) or exits
# 124/137 (client) -- both treated as a load failure by the caller (dataset -> not loaded -> null).
# The oldest versions do not have the parameter ("cannot change configuration parameter
# "statement_timeout""), and a SET that fails takes the statement after it along: every load
# and every query of these versions failed with it. detect_statement_timeout() finds it out
# once; without the parameter only the timeout of the client applies.
STATEMENT_TIMEOUT=1
PGload() { local set=""
           [ "${STATEMENT_TIMEOUT}" = 1 ] && set="SET statement_timeout=${LOAD_TIMEOUT}000; "
           timeout -k 10 "$((LOAD_TIMEOUT + 60))" docker run --rm -i --network host -e PGPASSWORD="${PASSWORD}" \
                "${PSQL_IMAGE}" psql -h127.0.0.1 -p5432 -U "${DBUSER}" -d "${DBNAME}" -v ON_ERROR_STOP=0 \
                -tAc "${set}$1" 2>&1; }
detect_statement_timeout() {
    # Not `PG ... | grep -q`: psql exits with 1 after an error, and with it the pipeline (pipefail).
    local out; out=$(PG "SET statement_timeout=1000;")
    if printf '%s' "${out}" | grep -q 'ERROR:'; then
        STATEMENT_TIMEOUT=0
        echo "CedarDB ${VERSION}: no statement_timeout -> the timeout of the client only, and a restart of the server after it" >&2
    fi
}

drop_caches() { sync; echo 3 | sudo tee /proc/sys/vm/drop_caches >/dev/null 2>&1; }
parquet_path() { printf '%s/%s.parquet' "${CPARQUET}" "$1"; }

start_server() {
    # -v: the image declares a volume for its data directory, and without it every removed
    # container leaves its data on the disk: a server per dataset filled the disk that way
    # on the machines that also hold the CSV files.
    docker rm -f -v "${CONTAINER}" >/dev/null 2>&1
    mkdir -p "${CSVDIR}"      # or docker creates it, owned by root
    echo "starting CedarDB ${VERSION} (${IMAGE})" >&2
    # shellcheck disable=SC2086
    docker run -d --name "${CONTAINER}" -e CEDAR_PASSWORD="${PASSWORD}" ${SERVER_ENV} -p 5432:5432 \
        -v "${PARQUET}:${CPARQUET}:ro" -v "${CSVDIR}:/csv:ro" "${IMAGE}" >/dev/null || return 1
    local waited=0
    until PG 'SELECT 1' 2>/dev/null | grep -q '^1$'; do
        # A container that exited is not going to answer: show what it said and stop waiting.
        if [ "$(docker inspect -f '{{.State.Running}}' "${CONTAINER}" 2>/dev/null)" != true ]; then
            # The entrypoint of the image v2025-05-12 fails on the default user ("Creating
            # superuser: postgres", then this error; v2025-05-12b of the same day has it
            # fixed). It works with a user and a database of another name.
            local said; said=$(docker logs --tail 20 "${CONTAINER}" 2>&1)
            if [ -z "${SERVER_ENV}" ] && grep -q 'ALTER ROLE on roles with owned objects' <<<"${said}"; then
                echo "CedarDB ${VERSION}: the image cannot set up the user postgres -> the user and the database 'bench'" >&2
                SERVER_ENV="-e CEDAR_USER=bench -e CEDAR_DB=bench"; DBUSER=bench; DBNAME=bench
                start_server; return $?
            fi
            echo "CedarDB exited at startup:" >&2
            docker logs --tail 20 "${CONTAINER}" 1>&2
            return 1
        fi
        sleep 3; waited=$((waited + 3))
        if [ "${waited}" -gt 300 ]; then
            echo "CedarDB did not come up in 300s:" >&2
            docker logs --tail 20 "${CONTAINER}" 1>&2
            return 1
        fi
    done
    echo "CedarDB up ($(PG 'SELECT version()' 2>/dev/null | head -1))" >&2
}

# What the server said last, and whether earlyoom (see ../cloud-init-db.sh.in) terminated it:
# without this a dead server leaves no trace of the reason in the log.
why_down() {
    echo "--- the last lines of the CedarDB log:" >&2
    docker logs --tail 8 "${CONTAINER}" 2>&1 | cut -c1-300 >&2
    if command -v journalctl >/dev/null 2>&1; then
        echo "--- earlyoom in the last 5 minutes:" >&2
        journalctl -t earlyoom --since '-5 min' --no-pager 2>/dev/null | grep -E 'sending|low memory' | tail -3 | cut -c1-300 >&2
    fi
    echo "--- memory: $(free -m 2>/dev/null | awk '/^Mem:/ {print "total " $2 " MB, used " $3 " MB, available " $7 " MB"}')" >&2
}

# A heavy query can exhaust the memory: earlyoom terminates the CedarDB server and the container
# exits. Without recovery every later query -- and dataset -- just fails to connect and returns
# null. Detect a down server and start the same container again: its data directory is inside
# it, so the loaded dataset survives. The terminated server shuts down for a while, and
# `docker start` of a container that is still running does nothing, so wait until it has
# exited first (stop it if it does not); the recovery of a large dataset takes minutes.
# If the server does not come back, a fresh one replaces it and DATA_LOST tells the run loop
# that the dataset has to be loaded again. A file, not a variable: run_query, which calls
# this, runs in a subshell.
is_up()      { PG 'SELECT 1' 2>/dev/null | grep -q '^1$'; }
is_running() { [ "$(docker inspect -f '{{.State.Running}}' "${CONTAINER}" 2>/dev/null)" = true ]; }
ensure_up() {
    # "down": the server is known to be shutting down, although it may still answer.
    # "restart": it is up but has to be stopped, as it runs a query that nobody waits for.
    local mode="${1:-}" waited=0
    [ -n "${mode}" ] || { is_up && return 0; }
    if [ "${mode}" = restart ]; then
        echo "CedarDB ${VERSION}: restarting the container" >&2
        docker stop -t 30 "${CONTAINER}" >/dev/null 2>&1
    else
        echo "CedarDB ${VERSION} unreachable -- restarting the container" >&2
        why_down
        while is_running && [ "${waited}" -lt "${SHUTDOWN_WAIT}" ]; do sleep 3; waited=$((waited + 3)); done
        is_running && { echo "still running after ${waited}s; stopping it" >&2; docker stop -t 30 "${CONTAINER}" >/dev/null 2>&1; }
    fi
    docker start "${CONTAINER}" >/dev/null 2>&1
    local t0=${SECONDS}
    until is_up; do
        # It exited again or does not answer: the data cannot be recovered.
        if ! is_running || [ "$((SECONDS - t0))" -gt "${RECOVERY_WAIT}" ]; then
            echo "restart failed after $((SECONDS - t0))s; recreating (the loaded data is lost)" >&2
            docker logs --tail 8 "${CONTAINER}" 2>&1 | cut -c1-300 >&2
            : > "${DATA_LOST}"
            start_server; return $?
        fi
        sleep 3
    done
    echo "CedarDB is back after ${waited}s of shutdown and $((SECONDS - t0))s of startup" >&2
    return 0
}
stop_server() { docker rm -f -v "${CONTAINER}" >/dev/null 2>&1; }

# Postgres column DDL for a table's Parquet basename, derived from the Native schema (names
# lowercased to match; unsigned ints widened to signed; FixedString/String -> text).
pg_ddl() {
    "${CHL}" --query "DESCRIBE TABLE file('${DATA}/$1.native.zst', Native) FORMAT TSV" 2>/dev/null \
      | awk -F'\t' '{n=tolower($1); t=$2; gsub(/^Nullable\(/,"",t); sub(/\)$/,"",t);
          if (t ~ /^FixedString/ || t=="String") pt="text";
          else if (t=="UInt8"||t=="Int8"||t=="Int16"||t=="UInt16") pt="integer";
          else if (t=="UInt32"||t=="Int32"||t=="UInt64"||t=="Int64") pt="bigint";
          else if (t=="Float32") pt="real"; else if (t=="Float64") pt="double precision";
          else if (t=="Date") pt="date"; else if (t=="DateTime") pt="timestamp"; else pt="text";
          printf "%s%s %s", (NR>1?", ":""), n, pt}'
}

# Decide once whether this CedarDB version can read Parquet; if not, generate the CSVs we'll need.
detect_parquet() {
    local probe; probe="$(parquet_path "${PROBE_BASE}")"
    local out; out=$(PG "SELECT count(*) FROM '${probe}';")
    if printf '%s' "${out}" | grep -qi 'not supported'; then
        USE_CSV=1
        LOAD_TIMEOUT="${CSV_LOAD_TIMEOUT}"
        echo "CedarDB ${VERSION}: Parquet unsupported -> loading via CSV, up to ${LOAD_TIMEOUT}s per table" >&2
        local ds pair bases=""
        for ds in ${LOAD_DATASETS}; do
            [ -f "${HERE}/queries/${ds}.sql" ] || continue
            for pair in ${TABLES[$ds]}; do bases+=" ${pair##*:}"; done
        done
        # CEDAR=1 as well: the same values as in the Parquet variant (valid UTF-8, no zero bytes).
        CEDAR=1 CSV=1 PARQUET="${CSVDIR}" bash "${ROOT}/prepare-parquet.sh" ${bases} >&2 \
            || { echo "the conversion of the data failed" >&2; exit 1; }
    fi
}

# Load one dataset: a schema per dataset. Parquet CTAS where supported, else typed table + COPY CSV.
load_one_dataset() {
    local ds="$1" record="${2:-record}" pair table pq base out t0 ok=1
    ensure_up || { echo "LOAD ${ds}: server unavailable" >&2; return 1; }   # revive after a prior crash
    PG "DROP SCHEMA IF EXISTS \"${ds}\" CASCADE; CREATE SCHEMA \"${ds}\";" >/dev/null 2>&1
    t0=${SECONDS}
    for pair in ${TABLES[$ds]}; do
        table="${pair%%:*}"; base="${pair##*:}"; pq="$(parquet_path "${base}")"
        local rc
        if [ "${USE_CSV}" = 1 ]; then
            echo "=== CREATE ${ds}.${table} + COPY /csv/${base}.csv ===" >&2
            out=$(PGload "CREATE TABLE \"${ds}\".\"${table}\" ($(pg_ddl "${base}"));"; \
                  PGload "COPY \"${ds}\".\"${table}\" FROM '/csv/${base}.csv' WITH (FORMAT csv, NULL '\\N');"); rc=$?
        else
            echo "=== CREATE ${ds}.${table} FROM ${base}.parquet ===" >&2
            out=$(PGload "CREATE TABLE \"${ds}\".\"${table}\" AS SELECT * FROM '${pq}';"); rc=$?
            # Some versions cannot read some of the files ("Parquet Error: Unable to decode too
            # large RLE value" for mgbench in v2025-11-06 ... v2025-12-19, "Parquet: Tried to
            # read of bounds" for tpcds_catalog_page in v2026-03-19), while every other version
            # reads them. Such a table is loaded through CSV, as in the versions without
            # Parquet; the time of the conversion does not count as load time.
            if printf '%s' "${out}" | grep -qE 'ERROR: +Parquet'; then
                echo "LOAD ${ds}.${table}: $(printf '%s' "${out}" | tr '\n' ' ' | grep -oE 'ERROR:.*' | cut -c1-120) -> loading it through CSV" >&2
                local c0=${SECONDS}
                if CEDAR=1 CSV=1 PARQUET="${CSVDIR}" bash "${ROOT}/prepare-parquet.sh" "${base}" >&2; then
                    t0=$((t0 + SECONDS - c0))
                    out=$(PGload "DROP TABLE IF EXISTS \"${ds}\".\"${table}\"; CREATE TABLE \"${ds}\".\"${table}\" ($(pg_ddl "${base}"));"; \
                          PGload "COPY \"${ds}\".\"${table}\" FROM '/csv/${base}.csv' WITH (FORMAT csv, NULL '\\N');"); rc=$?
                else
                    t0=$((t0 + SECONDS - c0))
                fi
            fi
        fi
        # CedarDB Community Edition caps total data size; exceeding it puts the DB in readonly
        # mode. Flag it so the run loop stops loading (already-loaded data stays queryable).
        if printf '%s' "${out}" | grep -qiE 'size limit|readonly'; then
            echo "LOAD ${ds}.${table}: CedarDB CE size limit reached; stopping further loads" >&2
            ok=0; SIZE_LIMIT_HIT=1; break
        fi
        if [ "${rc}" -eq 124 ] || [ "${rc}" -eq 137 ]; then
            # The server may still be loading: the rest of the dataset is not worth trying, and
            # the next dataset gets a fresh server.
            echo "LOAD ${ds}.${table} TIMED OUT after ${LOAD_TIMEOUT}s -> dataset skipped" >&2; ok=0; break
        elif printf '%s' "${out}" | grep -qE 'ERROR:|FATAL:'; then
            echo "LOAD ${ds}.${table} FAILED: $(printf '%s' "${out}" | tr '\n' ' ' | cut -c1-160)" >&2; ok=0
        elif ! printf '%s' "${out}" | grep -qE '^(SELECT|COPY) -?[0-9]+'; then
            # Neither an error of the server nor the tag of a completed load ("SELECT <rows>"):
            # the connection was lost, as when the server is terminated. The number may be
            # negative: the versions that load CSV count the rows in 32 bits, and the 3.47
            # billion rows of taxi come out as "COPY -829333154" (psql adds "could not
            # interpret result from server"), although the table is complete.
            echo "LOAD ${ds}.${table} FAILED: $(printf '%s' "${out}" | tr '\n' ' ' | cut -c1-300)" >&2; ok=0
        fi
    done
    if [ "${ok}" = 1 ] && [ "${record}" = record ]; then
        local bytes
        # Every table once: pg_class of v2025-08-20 lists each table twice, and the plain
        # sum over it reported twice the size for every dataset of that version.
        bytes=$(PG "SELECT COALESCE(SUM(s),0) FROM (SELECT DISTINCT c.oid AS o, pg_total_relation_size(c.oid) AS s FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='${ds}' AND c.relkind='r') AS t;" 2>/dev/null | tr -cd '0-9')
        printf '%s\t%s\t%s\n' "${ds}" "$((SECONDS - t0))" "${bytes:-0}" >> "${LOAD_STATS}"
    fi
}

dataset_fully_loaded() {
    local ds="$1" pair table out cnt
    for pair in ${TABLES[$ds]}; do
        table="${pair%%:*}"
        # PG() merges stderr, so a missing table yields an error whose text ("logs1") contains
        # digits -- extract only a line that is purely a number, and bail on any error.
        out=$(PG "SELECT count(*) FROM \"${ds}\".\"${table}\";")
        printf '%s' "${out}" | grep -qiE 'error|does not exist' && return 1
        cnt=$(printf '%s' "${out}" | grep -oxE '[0-9]+' | head -1)
        [ -n "${cnt}" ] && [ "${cnt}" != "0" ] || return 1
    done
    return 0
}

null_row() { local i out="["; for i in $(seq 1 "${TRIES}"); do out+="null"; [ "${i}" -ne "${TRIES}" ] && out+=", "; done; echo "${out}]"; }

# Run one query TRIES times in ONE psql session (first cold, rest hot). psql's \timing prints
# "Time: X.XXX ms" per statement. search_path is set BEFORE \timing so only the query is
# timed; a query that errors prints an ERROR (and no/garbage timing) -> null the whole row.
# The session stops at the first error (ON_ERROR_STOP): the row is null anyway, and a query
# that runs into the timeout is not repeated TRIES times.

# One psql session with N tries of a query, bounded by a timeout of the client. Prints the
# output of psql; the status is that of `timeout` (124 or 137 when it fired).
query_session() {
    local ds="$1" query="$2" n="$3" limit="$4" i script
    script="SET search_path TO \"${ds}\";"$'\n'
    [ "${STATEMENT_TIMEOUT}" = 1 ] && script+="SET statement_timeout=${QUERY_TIMEOUT}000;"$'\n'
    script+="\\timing on"$'\n'
    for i in $(seq 1 "${n}"); do script+="${query};"$'\n'; done
    printf '%s' "${script}" | timeout -k 10 "${limit}" docker run --rm -i --network host \
        -e PGPASSWORD="${PASSWORD}" "${PSQL_IMAGE}" psql -h127.0.0.1 -p5432 -U "${DBUSER}" -d "${DBNAME}" -v ON_ERROR_STOP=1 2>&1
}

run_query() {
    local ds="$1" query="$2" label="${3:-query}" i out rc reals
    drop_caches
    # Server-side statement_timeout aborts a hung query INSIDE CedarDB (a client-side `timeout`
    # only kills the throwaway psql client -- the query keeps running on the server and blocks
    # everything after it). Set before \timing so it isn't itself timed. The client-side timeout
    # (with -k to SIGKILL) is a backstop covering the whole TRIES session.
    if [ "${STATEMENT_TIMEOUT}" = 1 ]; then
        out=$(query_session "${ds}" "${query}" "${TRIES}" "$((QUERY_TIMEOUT * TRIES + 60))"); rc=$?
    else
        # A version without the parameter: the first try alone, so that a query over the
        # timeout costs one timeout and not TRIES of them, then the rest. After a timeout of
        # the client the server still runs the query, and is restarted (it keeps the data).
        out=$(query_session "${ds}" "${query}" 1 "$((QUERY_TIMEOUT + 10))"); rc=$?
        if [ "${rc}" -ne 124 ] && [ "${rc}" -ne 137 ] && [ "${TRIES}" -gt 1 ] && ! printf '%s' "${out}" | grep -qE 'ERROR:|FATAL:'; then
            out+=$'\n'"$(query_session "${ds}" "${query}" "$((TRIES - 1))" "$(((QUERY_TIMEOUT + 10) * (TRIES - 1)))")"; rc=$?
        fi
        if [ "${rc}" -eq 124 ] || [ "${rc}" -eq 137 ]; then
            echo "${label}: FAILED: no answer in ${QUERY_TIMEOUT}s (the timeout of the client)" >&2
            ensure_up restart >&2 || true
            null_row; return
        fi
    fi
    # Match psql's error prefix ("ERROR:"/"FATAL:"), not "error" in result data.
    if printf '%s' "${out}" | grep -qE 'ERROR:|FATAL:'; then
        echo "${label}: FAILED: $(printf '%s' "${out}" | tr '\n' ' ' | grep -oE '(ERROR|FATAL):[^|]*' | head -1 | cut -c1-160)" >&2
        # "canceled" is the statement timeout, but also a server that is being terminated
        # ("server side shutdown"): bring it back now, or the next queries fail with it.
        if printf '%s' "${out}" | grep -q 'server side shutdown'; then ensure_up down >&2 || true
        else ensure_up >&2 || true; fi
        null_row; return
    fi
    mapfile -t reals < <(printf '%s' "${out}" | grep -oiE 'Time:[[:space:]]+[0-9.]+[[:space:]]*ms' | grep -oE '[0-9.]+')
    # No timings at all usually means the query crashed the server (connection dropped, which
    # doesn't print "ERROR:"). Revive it so the rest of the run isn't lost to a dead server.
    if [ "${#reals[@]}" -eq 0 ]; then
        echo "${label}: no timing (server may have crashed)" >&2
        ensure_up || true
    fi
    if [ "${STATEMENT_TIMEOUT}" = 0 ] && printf '%s\n' "${reals[@]}" | awk -v t="${QUERY_TIMEOUT}" '$1 > t * 1000 {f = 1} END {exit !f}'; then
        echo "${label}: FAILED: over the timeout of ${QUERY_TIMEOUT}s" >&2
        null_row; return
    fi
    local res="[" v
    for i in $(seq 1 "${TRIES}"); do
        v="${reals[$((i-1))]:-}"
        if [ -n "${v}" ]; then v=$(awk -v x="${v}" 'BEGIN{printf "%.4f", x/1000}'); else v="null"; fi
        res+="${v}"; [ "${i}" -ne "${TRIES}" ] && res+=", "
    done
    echo "${res}]"
}

actual_version() { PG 'SELECT version()' 2>/dev/null | head -1; }
release_date()   { awk -F'\t' -v v="${VERSION}" '$1==v{print $3; exit}' "${HERE}/versions.tsv"; }

emit_load_time_json() {
    local loaded=" ${1:-} "
    [ -s "${LOAD_STATS}" ] && awk -F'\t' -v L="${loaded}" 'index(L," "$1" ")>0{s[$1]+=$2} END{printf "{"; for(d in s)printf "%s\"%s\": %s",(n++?", ":""),d,s[d]; printf "}"}' "${LOAD_STATS}" || printf '{}'
}
emit_data_size_json() {
    local loaded=" ${1:-} "
    [ -s "${LOAD_STATS}" ] && awk -F'\t' -v L="${loaded}" 'index(L," "$1" ")>0{s[$1]+=$3} END{printf "{"; for(d in s)printf "%s\"%s\": %s",(n++?", ":""),d,s[d]; printf "}"}' "${LOAD_STATS}" || printf '{}'
}

run_benchmark() {
    local ACTUAL RELEASE ds query qnum=0 row ds_loaded reloads FULLY_LOADED=""
    local rows="${HERE}/logs/${VERSION}.rows"; : > "${rows}"
    ACTUAL="$(actual_version)"; RELEASE="$(release_date)"
    echo "benchmarking CedarDB ${VERSION} (reports ${ACTUAL:-unknown}, released ${RELEASE:-unknown})" >&2
    # CedarDB Community Edition caps total DB size (64 GB), so process one dataset at a time:
    # load it, run its queries, then go on with the next in a fresh server.
    for ds in ${QUERY_ORDER}; do
        [ -f "${HERE}/queries/${ds}.sql" ] || continue
        ds_loaded=0; reloads=0
        case " ${LOAD_DATASETS} " in *" ${ds} "*)
            # A fresh server (an empty container) for every dataset, for two reasons. DROP does
            # not give back the size budget of the Community Edition, so the datasets would
            # accumulate up to the 64 GB cap, where the database becomes read-only. And the
            # server keeps the memory of its buffers: after a large dataset the next load
            # starts with the memory already full, and earlyoom terminates the server in the
            # middle of it. A dataset that exceeds 64 GB alone stays null.
            if [ "${SERVER_USED}" = 1 ]; then
                start_server || { echo "cannot start CedarDB ${VERSION} for ${ds}" >&2; }
            fi
            SERVER_USED=1; SIZE_LIMIT_HIT=0
            load_one_dataset "${ds}"
            if dataset_fully_loaded "${ds}"; then ds_loaded=1; FULLY_LOADED+=" ${ds}"
            else echo "=== ${ds}: not fully loaded; skipping ===" >&2; fi ;;
        esac
        rm -f "${DATA_LOST}"        # a server recreated before or during the load lost nothing of this dataset
        while IFS= read -r query <&3; do
            [ -z "${query}" ] && continue
            query="${query%;}"; qnum=$((qnum + 1))
            # The previous query took the server down and it came back empty: load the dataset
            # again (its load time and size are recorded already), or the rest of its queries
            # would fail for the lack of the tables and not by themselves.
            if [ -e "${DATA_LOST}" ]; then
                rm -f "${DATA_LOST}"
                if [ "${ds_loaded}" = 1 ]; then
                    reloads=$((reloads + 1))
                    if [ "${reloads}" -le "${MAX_RELOADS}" ]; then
                        echo "=== ${ds}: loading again, the server was recreated (${reloads} of ${MAX_RELOADS}) ===" >&2
                        load_one_dataset "${ds}" norecord
                        dataset_fully_loaded "${ds}" || { echo "=== ${ds}: not loaded again; skipping the rest of it ===" >&2; ds_loaded=0; }
                        rm -f "${DATA_LOST}"
                    else
                        echo "=== ${ds}: the server was recreated more than ${MAX_RELOADS} times; skipping the rest of it ===" >&2
                        ds_loaded=0
                    fi
                fi
            fi
            if [ "${ds_loaded}" = 0 ]; then row="$(null_row)"
            else row="$(run_query "${ds}" "${query}" "q${qnum} [${ds}]")"; echo "q${qnum} [${ds}]: ${row}" >&2; fi
            printf '%s\n' "${row}" >> "${rows}"
        done 3< "${HERE}/queries/${ds}.sql"
        # The CSV of a dataset is not needed after its queries, and it is large (ssb: 215 GB).
        if [ "${USE_CSV}" = 1 ]; then
            local pair
            for pair in ${TABLES[$ds]}; do rm -f "${CSVDIR}/${pair##*:}.csv"; done
        fi
    done
    {
        echo '{'
        echo "    \"system\": \"CedarDB\","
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
# Generate any missing CedarDB-typed Parquet for the datasets we will load (idempotent).
bases=""
for ds in ${LOAD_DATASETS}; do
    [ -f "${HERE}/queries/${ds}.sql" ] || continue
    for pair in ${TABLES[$ds]}; do bases+=" ${pair##*:}"; done
done
# One file first, for detect_parquet() to try: a version without Parquet does not have to
# wait for the Parquet of all the data, nor to keep it on the disk next to the CSV.
case " ${bases} " in
    *" uk_price_paid "*) PROBE_BASE=uk_price_paid ;;
    *) PROBE_BASE="$(set -- ${bases}; echo "${1:-}")" ;;
esac
[ -n "${PROBE_BASE}" ] || { echo "no dataset to load" >&2; exit 1; }
CEDAR=1 PARQUET="${PARQUET}" bash "${ROOT}/prepare-parquet.sh" "${PROBE_BASE}" >&2 || { echo "the conversion of the data failed" >&2; exit 1; }
start_server || { echo "cannot start CedarDB ${VERSION}" >&2; exit 1; }
detect_statement_timeout
detect_parquet
if [ "${USE_CSV}" = 0 ]; then
    CEDAR=1 PARQUET="${PARQUET}" bash "${ROOT}/prepare-parquet.sh" ${bases} >&2 || { echo "the conversion of the data failed" >&2; exit 1; }
fi
: > "${LOAD_STATS}"
SIZE_LIMIT_HIT=0
SERVER_USED=0      # 1 when the running server has had a dataset loaded
run_benchmark      # loads, benchmarks, and drops each dataset in turn (CE 64 GB cap)
