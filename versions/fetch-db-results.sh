#!/bin/bash -e

# Fetch the latest Versions Benchmark result of the DuckDB / StarRocks / CedarDB versions from
# the sink database (sink.data, kind = "versions-benchmark", sent by cloud-init-db.sh.in from
# the same c7a.4xlarge machines as the ClickHouse runs) and write
# <engine>/results/<version>.json. Then regenerate the page data with ./generate-results.sh.
#
#   CONNECTION_PARAMS='--user sink --host play.clickhouse.com --secure' ./fetch-db-results.sh
#   ./fetch-db-results.sh duckdb                 # only this engine
#
# By default every version listed in <engine>/versions.tsv is refetched, and a result file of
# a version that is not listed any more is removed. SINCE_HOURS=<n> instead fetches only the
# versions that sent a result within the last n hours and leaves the other files alone.
#
# Unlike the results of ClickHouse (fetch-results.sh, run hourly by collect-new-results.sh),
# these are not collected automatically: run this by hand and review what it brings.
#
# The sink accepts inserts from anyone on the Internet, so a row of it is only a claim that a
# benchmark ran. Only the versions of <engine>/versions.tsv are looked up (the list, not the
# sink, says what a file is named and when the version was released), and a row is used only
# if check-result.py finds it to be the document cloud-init-db.sh.in sends and nothing else.

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${HERE}"
CH() { clickhouse-client ${CONNECTION_PARAMS} "$@"; }

SINCE_HOURS="${SINCE_HOURS:-}"
[[ "${SINCE_HOURS}" =~ ^[0-9]*$ ]] || { echo "SINCE_HOURS must be a number of hours" >&2; exit 1; }
WINDOW=""
if [ -n "${SINCE_HOURS}" ]; then WINDOW="AND time >= now() - INTERVAL ${SINCE_HOURS} HOUR"; fi

TMP="$(mktemp -d)"
trap 'rm -rf "${TMP}"' EXIT

# The directory of an engine -> its name in the results.
declare -A NAME=( [duckdb]=DuckDB [starrocks]=StarRocks [cedardb]=CedarDB )
# A version as <engine>/versions.tsv names it: 1.5.4, 4.0.12, v2026-06-23. It is pasted into
# the query and into the file name below.
VERSION_RE='^v?[0-9]+([.-][0-9]+){2}[a-z]?$'

ENGINES="${*:-duckdb starrocks cedardb}"
for dir in ${ENGINES}; do
    system="${NAME[${dir}]:-}"
    [ -n "${system}" ] || { echo "unknown engine: ${dir}" >&2; exit 1; }
    mkdir -p "${dir}/results"

    # The versions with a row in the window, to skip the lookups of the rest.
    CH --query "
        SELECT DISTINCT JSONExtractString(content, 'version')
        FROM sink.data
        WHERE JSONExtractString(content, 'kind') = 'versions-benchmark'
          AND JSONExtractString(content, 'system') = '${system}'
          ${WINDOW}
        FORMAT TSV" > "${TMP}/in-sink.tsv"

    fetched=0
    while IFS=$'\t' read -r v _image date; do
        [[ "${v}" =~ ${VERSION_RE} ]] || continue
        grep -qxF "${v}" "${TMP}/in-sink.tsv" || continue
        # The most recent run of this version that check-result.py accepts, see
        # fetch-results.sh.
        CH --query "
            SELECT content FROM sink.data
            WHERE JSONExtractString(content, 'kind') = 'versions-benchmark'
              AND JSONExtractString(content, 'system') = '${system}'
              AND JSONExtractString(content, 'version') = '${v}'
              AND length(content) < 1000000
            ORDER BY time DESC
            LIMIT 100
            FORMAT JSONEachRow" > "${TMP}/rows.jsonl"
        # -I: no module is imported from the current directory or the environment.
        if ! python3 -I "${HERE}/check-result.py" "${TMP}/rows.jsonl" "${v}" "${TMP}/content.json" "${system}"; then
            echo "  SKIP ${system} ${v}: no valid result in the sink" >&2
            continue
        fi
        # Compact sorted JSON, one line per file, with the release date of the list.
        jq -cS --arg date "${date}" '. + {release_date: $date}' "${TMP}/content.json" > "${TMP}/result.json"
        mv "${TMP}/result.json" "${dir}/results/${v}.json"
        fetched=$((fetched + 1))
    done < <(./list-versions.sh "${dir}")
    echo "fetched ${fetched} ${system} results from the sink${SINCE_HOURS:+ (of the last ${SINCE_HOURS}h)}" >&2

    # A version that left the list (StarRocks keeps one patch per major.minor) leaves the page.
    if [ -z "${SINCE_HOURS}" ]; then
        for f in "${dir}"/results/*.json; do
            [ -e "${f}" ] || continue
            v="$(basename "${f}" .json)"
            if ! ./list-versions.sh "${dir}" | cut -f1 | grep -qxF "${v}"; then
                rm -f "${f}"; echo "  dropped ${f} (not in ${dir}/versions.tsv)" >&2
            fi
        done
    fi
    echo "  ${dir}/results has $(ls "${dir}"/results/*.json 2>/dev/null | wc -l) files" >&2
done
