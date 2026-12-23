#!/bin/bash -e

# Fetch the latest Versions Benchmark result for every version from the sink database
# (sink.data, rows with kind = "versions-benchmark", sent by cloud-init.sh.in) and write
# results/<version>.json, enriched with the release date. The committed result files are
# produced solely by this script -- do not edit them by hand.
#
# Connection settings come from $CONNECTION_PARAMS, as in the repo's collect-results.sh:
#   CONNECTION_PARAMS='--user check_benchmark_results --password *** --host play.clickhouse.com --secure' \
#       ./fetch-results.sh
#
# Then regenerate the page data with ./generate-results.sh.
#
# By default every version in the sink is refetched and results/ is rebuilt from
# scratch. SINCE_HOURS=<n> instead fetches only the versions that sent a result within
# the last n hours and leaves the other files alone -- the incremental mode the hourly
# collector uses (collect-new-results.sh).
#
# The sink accepts inserts from anyone on the Internet, so a row of it is only a claim
# that a benchmark ran, while the result files are merged without a review and shown on
# the website. A version is taken only if it looks like one (it goes into a query and
# into a file name below), and a row is used only if check-result.py finds it to be the
# document cloud-init.sh.in sends and nothing else.

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${HERE}"
CH() { clickhouse-client ${CONNECTION_PARAMS} "$@"; }

SINCE_HOURS="${SINCE_HOURS:-}"
[[ "${SINCE_HOURS}" =~ ^[0-9]*$ ]] || { echo "SINCE_HOURS must be a number of hours" >&2; exit 1; }
WINDOW=""
if [ -n "${SINCE_HOURS}" ]; then WINDOW="AND time >= now() - INTERVAL ${SINCE_HOURS} HOUR"; fi

mkdir -p results
TMP="$(mktemp -d)"
trap 'rm -rf "${TMP}"' EXIT

# A version as list-versions.sh names it: 26.11.1.2942, 1.1.54310, a bare revision
# number of an old tag (53996), or master.
VERSION_RE='^([0-9]+([.][0-9]+){0,4}|master)$'

# Release-date lookup. list-versions.sh resolves it (column 3) for published and tagged
# builds from the authoritative version_date.tsv; the reconstructed monthly snapshots are
# not in that list, so fall back to their commit date in build-from-source/monthly.tsv.
LV="$(./list-versions.sh 2>/dev/null || true)"

# For calendar versions (18.x onwards) the page groups by YY.MM (major.minor). Use the
# date of the FIRST release in that YY.MM line so the group sorts/displays by when the
# release series began, not by the latest patch. GROUP_FIRST maps "YY.MM" -> earliest
# date, computed from the full release list in version_date.tsv.
VD="prepare-data/data/version_date.tsv"
declare -A GROUP_FIRST
if [ -s "${VD}" ]; then
    while IFS=$'\t' read -r mm d; do GROUP_FIRST["${mm}"]="${d}"; done < <(
        awk -F'\t' '{ v=$1; sub(/^v/,"",v); n=split(v,a,".");
            if (n>=2) { k=a[1]"."a[2]; if (!(k in m) || $2 < m[k]) m[k]=$2 } }
            END { for (k in m) print k"\t"m[k] }' "${VD}")
fi

reldate() {
    local v="$1" d mm
    [ "${v}" = "master" ] && { date -u +%F; return; }   # the dev tip: use the current date
    if [[ "${v}" =~ ^([0-9]+)\.([0-9]+)\. ]] && [ "${BASH_REMATCH[1]}" -ge 18 ]; then
        mm="${BASH_REMATCH[1]}.${BASH_REMATCH[2]}"
        [ -n "${GROUP_FIRST[$mm]:-}" ] && { printf '%s' "${GROUP_FIRST[$mm]}"; return; }
    fi
    d="$(awk -F'\t' -v v="$v" '$1==v{print $3; exit}' <<<"${LV}")"
    [ -z "${d}" ] && d="$(awk -F'\t' -v v="$v" '$1==v{print $3; exit}' build-from-source/monthly.tsv 2>/dev/null)"
    printf '%s' "${d}"
}

# Only ClickHouse: the same kind was also used for runs of other systems (DuckDB, StarRocks,
# CedarDB in 2026-07), which carry a `system` field; the ClickHouse runs have none.
#
# A complete result has one entry per query: 349 now, or 344 for the runs made before
# jsonbench was added (apply-minvers.py pads those with nulls for its queries).
mapfile -t VERSIONS < <(CH --query "
    SELECT DISTINCT JSONExtractString(content, 'version') AS v
    FROM sink.data
    WHERE JSONExtractString(content, 'kind') = 'versions-benchmark' AND v != ''
      AND match(v, '${VERSION_RE}')
      AND length(JSONExtractArrayRaw(content, 'result')) IN (344, 349)
      AND JSONExtractString(content, 'system') IN ('', 'ClickHouse')
      ${WINDOW}
    ORDER BY v
    FORMAT TSV")

echo "fetching ${#VERSIONS[@]} versions from the sink${SINCE_HOURS:+ (results of the last ${SINCE_HOURS}h)}" >&2
# A full fetch rebuilds the directory; an incremental one only overwrites the versions
# it fetched, keeping the files of everything that did not run in the window.
if [ -z "${SINCE_HOURS}" ]; then rm -f results/*.json; fi
for v in "${VERSIONS[@]}"; do
    [ -z "${v}" ] && continue
    # The version is pasted into the query and into the file name below.
    [[ "${v}" =~ ${VERSION_RE} ]] || continue
    # The most recent run of this version that check-result.py accepts: the rows come
    # the latest first (JSONEachRow: a row is one line whatever its content has
    # inside), so a later row that is not a result does not hide the result before it.
    CH --query "
        SELECT content FROM sink.data
        WHERE JSONExtractString(content, 'kind') = 'versions-benchmark'
          AND JSONExtractString(content, 'version') = '${v}'
          AND length(JSONExtractArrayRaw(content, 'result')) IN (344, 349)
          AND JSONExtractString(content, 'system') IN ('', 'ClickHouse')
          AND length(content) < 1000000
        ORDER BY time DESC
        LIMIT 100
        FORMAT JSONEachRow" > "${TMP}/rows.jsonl"
    # -I: no module is imported from the current directory or the environment.
    if ! python3 -I "${HERE}/check-result.py" "${TMP}/rows.jsonl" "${v}" "${TMP}/vb-content.json"; then
        echo "  SKIP ${v}: no valid result in the sink" >&2
        continue
    fi
    # Skip runs whose data load did not complete: an OOM during the (parallel) load can
    # kill the server mid-INSERT and take the container down, leaving data_size null
    # and/or the big datasets unloaded (this is what repeatedly corrupted 18.10.3,
    # 1.1.54310/54327, 53989/53990 -- all from runs before the loader was fixed to bound
    # concurrency + retry). hits loads on every version, so a missing hits load time is a
    # reliable "incomplete run" signal. Such versions are simply left out until re-run.
    if jq -e '(.data_size == null) or (.load_time.hits == null)' "${TMP}/vb-content.json" >/dev/null 2>&1; then
        echo "  SKIP ${v}: incomplete load (data_size/hits missing) -- re-run needed" >&2
        continue
    fi
    rd="$(reldate "${v}")"
    # Keep the recorded fields; add release_date (preferring one already in the payload).
    # Compact one line per file: these are generated artifacts, kept small in git.
    # Prefer a non-empty release_date already in the payload; otherwise use the looked-up
    # one (reldate). Note jq's // only defaults on null, not on an empty string, so an empty
    # payload release_date (what run-version.sh writes when it couldn't resolve a date) must
    # be handled explicitly -- else it would shadow the value we just resolved here.
    jq -cS --arg rd "${rd}" \
        '. + {release_date: (if (.release_date // "") != "" then .release_date
                             elif $rd != "" then $rd else null end)}' \
        "${TMP}/vb-content.json" > "results/${v}.json"
    echo "  results/${v}.json (released ${rd:-unknown})" >&2
done
echo "wrote $(ls results/*.json 2>/dev/null | wc -l) result files" >&2

# Name files without a dotted version prefix (bare revision-number tag builds such as
# 53996) after their server-reported actual_version (1.1.53996), so every committed file
# is named by a real version. Several consecutive tag builds can report the same version
# (the revision wasn't bumped every tag), so dedupe by keeping the highest tag -- it is
# the one matching the reported revision -- and set that file's version field to match.
declare -A best
for f in results/*.json; do
    v="$(basename "${f}" .json)"
    case "${v}" in [0-9]*.[0-9]*|master) continue ;; esac   # dotted prefix, or the master tip: keep as-is
    av="$(jq -r '.actual_version // empty' "${f}")"; [ -z "${av}" ] && continue
    if [ -z "${best[${av}]:-}" ] || [ "${v}" -gt "${best[${av}]}" ]; then best[${av}]="${v}"; fi
done
for f in results/*.json; do
    v="$(basename "${f}" .json)"
    case "${v}" in [0-9]*.[0-9]*|master) continue ;; esac
    av="$(jq -r '.actual_version // empty' "${f}")"; [ -z "${av}" ] && continue
    if [ "${v}" = "${best[${av}]}" ]; then
        jq -cS --arg av "${av}" '.version = $av' "${f}" > results/.rename.tmp
        rm -f "${f}"; mv results/.rename.tmp "results/${av}.json"
        echo "  renamed ${v}.json -> ${av}.json" >&2
    else
        rm -f "${f}"; echo "  dropped ${v}.json (duplicate of ${av})" >&2
    fi
done

# One result per release line: like list-versions.sh, keep only the latest patch within each
# major.minor of the calendar versions (18.x onwards), which the page shows as major.minor.
# When a newer patch of a line is benchmarked (e.g. the JSONBench backfill ran 26.3.60.2
# where 26.3.13.31 had run before), its result replaces the older one instead of appearing
# as a second "26.3".
for f in $(ls results/*.json 2>/dev/null | sed 's|^results/||; s|\.json$||' \
           | awk -F. '$1 ~ /^[0-9]+$/ && $1 >= 18 && NF >= 3' | sort -V \
           | awk -F. '{k = $1"."$2; if (k in last) print last[k]; last[k] = $0}'); do
    rm -f "results/${f}.json"; echo "  dropped ${f}.json (a later patch of its release line is in)" >&2
done

# Normalise every result to the current per-query minimum versions (queries/*.minver):
# the sink stores what each version produced under the minvers in effect WHEN it ran, which
# may predate the current ones, so re-apply them here for consistency (idempotent).
python3 "${HERE}/apply-minvers.py"
