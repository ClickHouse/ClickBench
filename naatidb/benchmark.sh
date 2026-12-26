#!/usr/bin/env bash
set -euo pipefail

: "${NAATIDB_CONNECTION_STRING:?Set NAATIDB_CONNECTION_STRING to your NaatiDB TLS connection URI}"
TRIES="${BENCH_TRIES:-3}"
CONCURRENT_CONNECTIONS="${BENCH_CONCURRENT_CONNECTIONS:-10}"
CONCURRENT_DURATION="${BENCH_CONCURRENT_DURATION:-600}"
CONCURRENT_SEED="${BENCH_CONCURRENT_SEED:-clickbench}"
HITS_FILE="${HITS_FILE:-hits.parquet}"

if [ ! -f "$HITS_FILE" ]; then
    ../lib/download-hits-parquet-single
fi

psql "$NAATIDB_CONNECTION_STRING" -X -v ON_ERROR_STOP=1 -q -c "DROP TABLE IF EXISTS hits;"
psql "$NAATIDB_CONNECTION_STRING" -X -v ON_ERROR_STOP=1 -q -f create.sql

start_t=$(date +%s.%N)
HITS_FILE="$HITS_FILE" ./load.sh
end_t=$(date +%s.%N)
awk -v s="$start_t" -v e="$end_t" 'BEGIN { printf "Load time: %.3f\n", e - s }'

: > result.csv
query_num=1
while IFS= read -r q || [ -n "$q" ]; do
    [ -z "$q" ] && continue
    results=()
    for try_idx in $(seq 1 "$TRIES"); do
        if raw_stderr=$(printf '%s\n' "$q" | ./query 2>&1 >/dev/null); then
            t=$(printf '%s\n' "$raw_stderr" | grep -E '^[0-9]+(\.[0-9]+)?$' | tail -n1)
            [ -z "$t" ] && t="null"
        else
            t="null"
            printf '%s\n' "$raw_stderr" >&2
        fi
        results+=("$t")
        echo "${query_num},${try_idx},${t}" >> result.csv
    done
    printf '[%s,%s,%s],\n' "${results[0]}" "${results[1]}" "${results[2]}"
    query_num=$((query_num + 1))
done < queries.sql

echo -n "Data size: "
./data-size

if [ "$CONCURRENT_DURATION" -gt 0 ]; then
    stats_dir=$(mktemp -d)
    deadline=$(($(date +%s) + CONCURRENT_DURATION))
    for c in $(seq 1 "$CONCURRENT_CONNECTIONS"); do
        python3 - "$NAATIDB_CONNECTION_STRING" "$CONCURRENT_SEED" "$c" "$deadline" "$stats_dir/$c" <<'PY' &
import hashlib, random, subprocess, sys, time

conn, seed, cid, deadline, out_path = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), sys.argv[5]
queries = [line.strip() for line in open("queries.sql") if line.strip()]
seed_int = int.from_bytes(hashlib.sha256(f"{seed}-{cid}".encode()).digest()[:8], "big")
perm = list(range(len(queries)))
random.Random(seed_int).shuffle(perm)

proc = subprocess.Popen(
    ["psql", conn, "-X", "-q", "-t", "-A", "-v", "ON_ERROR_STOP=1"],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=subprocess.DEVNULL,
    text=True,
    bufsize=1,
)
ok = 0
err = 0
idx = 0
try:
    while time.time() < deadline:
        q = queries[perm[idx]]
        marker = f"__NAATI_DONE_{idx}_{ok}_{err}__"
        proc.stdin.write(f"{q}\nSELECT '{marker}';\n")
        proc.stdin.flush()
        failed = False
        while True:
            line = proc.stdout.readline()
            if not line:
                failed = True
                break
            if line.strip() == marker:
                break
        if failed or proc.poll() is not None:
            err += 1
            proc = subprocess.Popen(
                ["psql", conn, "-X", "-q", "-t", "-A", "-v", "ON_ERROR_STOP=1"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
        else:
            ok += 1
        idx = (idx + 1) % len(queries)
finally:
    try:
        proc.stdin.close()
        proc.terminate()
    except Exception:
        pass
with open(out_path, "w") as f:
    f.write(f"{ok} {err}\n")
PY
    done
    wait
    total_ok=0
    total_err=0
    for f in "$stats_dir"/*; do
        [ -f "$f" ] || continue
        read -r ok err < "$f"
        total_ok=$((total_ok + ok))
        total_err=$((total_err + err))
    done
    rm -rf "$stats_dir"
    awk -v ok="$total_ok" -v d="$CONCURRENT_DURATION" 'BEGIN { if (ok > 0) printf "Concurrent QPS: %.3f\n", ok / d; else print "Concurrent QPS: null" }'
    awk -v e="$total_err" -v t="$((total_ok + total_err))" 'BEGIN { if (t > 0) printf "Concurrent error ratio: %.3f\n", e / t; else print "Concurrent error ratio: null" }'
else
    echo "Concurrent QPS: null"
    echo "Concurrent error ratio: null"
fi
