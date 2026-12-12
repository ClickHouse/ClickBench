#!/bin/bash

# Shared ClickBench driver.
#
# A per-system benchmark.sh sets a few env vars and then exec's this script.
# This script is designed to be invoked from a system directory (e.g.
# clickhouse/), so all script paths below are relative to the system dir.
#
# Required env:
#   BENCH_DOWNLOAD_SCRIPT  Name of a top-level download-hits-* script to fetch
#                          the dataset (e.g. "download-hits-parquet-single").
#                          Set to empty string for systems that read directly
#                          from a remote source (S3 datalake, remote services).
#
# Optional env:
#   BENCH_RESTARTABLE      "yes" (default) or "no". Tells the driver whether
#                          stop/start is meaningful for this system.
#                            yes — system has a daemon (or in-process server
#                                  wrapper) whose lifecycle matters. The
#                                  cold cycle is ./stop -> ./wait_stopped ->
#                                  ./drop_caches -> ./start -> ./check.
#                            no  — system has no daemon: ./start, ./stop,
#                                  and ./check are no-ops (embedded CLIs
#                                  like clickhouse-local, duckdb,
#                                  datafusion, sqlite, hyper, chdb,
#                                  spark variants).
#                                  Restarting would do nothing, and worse,
#                                  bench_wait_stopped would spin until its
#                                  60s timeout on every cold cycle because
#                                  ./check keeps succeeding. We skip the
#                                  stop/start/check dance entirely and
#                                  just drop_caches between queries.
#   BENCH_DURABLE          "yes" (default) or "no". Tells the driver whether
#                          the system's data survives a stop+start.
#                            yes — data is on disk (daemons like clickhouse,
#                                  or CLI tools like duckdb that operate on
#                                  a .db file). Between queries we just
#                                  restart for a cold process and rely on
#                                  drop_caches for OS pagecache.
#                            no  — data lives in process memory (in-process
#                                  servers: pandas/polars/duckdb-dataframe/
#                                  duckdb-memory/chdb-dataframe/daft/sirius).
#                                  Between queries we restart AND re-run
#                                  ./load, then roll the reload wall-clock
#                                  into the first ("cold") try so the cold
#                                  number genuinely measures load+query
#                                  rather than a warm query against a
#                                  freshly-loaded RAM dataset.
#   BENCH_TRIES            Number of times each query is run. Default 3.
#   BENCH_QUERIES_FILE     Path to a queries file, one query per line.
#                          Default "queries.sql" (in the system dir).
#   BENCH_CHECK_TIMEOUT    Seconds to wait for ./check to succeed. Default 300.
#   BENCH_QUERY_TIMEOUT    Wall-clock cap on a single ./query invocation, in
#                          seconds. Default 0 — no cap, the historical
#                          behaviour that every system keeps unless it opts
#                          in. When set, a try that runs past the cap is
#                          recorded as null AND the query's remaining tries
#                          are skipped (also null): a query that can't
#                          finish its cold run won't be rescued by two more
#                          attempts, and without the skip one hopeless query
#                          costs 3x the cap instead of 1x.
#                          For engines where a few queries run for hours
#                          this is the difference between a result row and
#                          no result at all. Turso on c6a.4xlarge spent ~7h
#                          inside Q5 (SELECT COUNT(DISTINCT UserID) FROM
#                          hits) and the global timeout then killed the run
#                          at query 5 of 43, discarding the four it had
#                          finished. Raising the global timeout doesn't fix
#                          that — it just moves where the run dies. Nulls
#                          are already how ClickBench reports queries a
#                          system can't do.
#   BENCH_CONCURRENT_CONNECTIONS
#                          Number of parallel workers in the QPS test
#                          that runs after the cold/warm sweep. Default 10.
#   BENCH_CONCURRENT_DURATION
#                          Wall-clock window for the QPS test, in seconds.
#                          Default 600. Set to 0 to skip the test (emits
#                          null).
#   BENCH_CONCURRENT_SWAP_LIMIT
#                          Swap-in rate, in MiB/s, that counts as thrashing
#                          during the QPS test. Default 10. Set to 0 to
#                          disable the guard. See issue #946.
#   BENCH_CONCURRENT_SWAP_WINDOW
#                          Seconds the swap-in rate must stay above the limit
#                          before the QPS test is terminated and recorded as
#                          null. Default 30. The rate is sampled every 5 s,
#                          so this is rounded up to a multiple of 5; 0 means
#                          one sample above the limit is enough.
#   BENCH_CONCURRENT_WORKER
#                          Optional path to a per-connection worker for the
#                          QPS test, used instead of forking ./query for every
#                          query. Called once per connection with the deadline
#                          (Unix seconds) as its argument and this connection's
#                          query order on stdin, one query per line; it cycles
#                          through the queries until the deadline, then prints
#                          "<successful> <failed>" on stdout. For systems whose
#                          ./query must open a new remote connection each time
#                          (e.g. motherduck), so the test measures the
#                          service's throughput, not connection setup.
#   BENCH_CONCURRENT_SEED  Seed shared across systems so that connection
#                          N hits the same query order on every engine
#                          (the per-connection permutation is derived
#                          deterministically from this seed + the
#                          connection index). Default "clickbench".
#   BENCH_STARTUP_TRIES    Number of cold startups measured after the load.
#                          Default 3, the median is reported. 0 skips the
#                          measurement (emits null).
#   BENCH_STARTUP_QUERY    The trivial query that an embedded
#                          (BENCH_RESTARTABLE=no) system runs through
#                          ./query to measure its startup. Default
#                          "SELECT 1". Systems whose query language is not
#                          SQL set their equivalent. See bench_startup_time.

set -e

# Defensive HOME export: cloud-init.sh.in stamps it too, but if an
# operator's local checkout predates that fix, the install/load/query
# scripts inherit an empty HOME and tools that follow XDG conventions
# (vcpkg, duckdb extension cache, go mod cache, gizmosql installer)
# fail in confusing ways. Pin to /root so every per-system step has a
# real home directory regardless.
export HOME="${HOME:-/root}"

# BENCH_DOWNLOAD_SCRIPT must be set (possibly to empty for "no download").
: "${BENCH_DOWNLOAD_SCRIPT?BENCH_DOWNLOAD_SCRIPT is required (set empty to skip)}"
: "${BENCH_RESTARTABLE:=yes}"
: "${BENCH_DURABLE:=yes}"
: "${BENCH_TRIES:=3}"
: "${BENCH_QUERIES_FILE:=queries.sql}"
: "${BENCH_CHECK_TIMEOUT:=300}"
: "${BENCH_QUERY_TIMEOUT:=0}"
: "${BENCH_CONCURRENT_CONNECTIONS:=10}"
: "${BENCH_CONCURRENT_DURATION:=600}"
: "${BENCH_CONCURRENT_SEED:=clickbench}"
: "${BENCH_CONCURRENT_SWAP_LIMIT:=10}"
: "${BENCH_CONCURRENT_SWAP_WINDOW:=30}"
: "${BENCH_CONCURRENT_WORKER:=}"
: "${BENCH_STARTUP_TRIES:=3}"
: "${BENCH_STARTUP_QUERY:=SELECT 1}"

# BENCH_QUERY_TIMEOUT is compared with -gt on every try. A non-numeric value
# would make that comparison fail under `set -e` — hours into the run, after
# the load, with an error message that says nothing about the typo. Check it
# once, up front.
if ! [[ "$BENCH_QUERY_TIMEOUT" =~ ^[0-9]+$ ]]; then
    echo "bench: BENCH_QUERY_TIMEOUT must be a non-negative integer of seconds," >&2
    echo "bench: got '${BENCH_QUERY_TIMEOUT}'" >&2
    exit 1
fi

# The same for the two settings of the swap guard: they are first used in the
# concurrent QPS test, after the whole sweep.
for bench_var in BENCH_CONCURRENT_SWAP_LIMIT BENCH_CONCURRENT_SWAP_WINDOW; do
    if ! [[ "${!bench_var}" =~ ^[0-9]+$ ]]; then
        echo "bench: $bench_var must be a non-negative integer, got '${!bench_var}'" >&2
        exit 1
    fi
done
unset bench_var

# Command prefix for every ./query invocation; empty when uncapped, so the
# default path is byte-for-byte the old one.
#
# Deliberately no --foreground: in its default mode timeout(1) puts ./query
# in a fresh process group and signals the whole group, so the engine
# process the script spawned (tursodb, a client binary, a JVM) dies with it.
# With --foreground only the wrapper script would be killed and the engine
# would be left orphaned, still holding the machine's RAM and disk bandwidth
# while the next query tries to run.
query_timeout_cmd=()
if [ "$BENCH_QUERY_TIMEOUT" -gt 0 ]; then
    query_timeout_cmd=(timeout "$BENCH_QUERY_TIMEOUT")
fi

# Resolve the directory containing this script so we can find sibling
# helpers (download-hits-*).
LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

bench_check_loop() {
    local i last_err
    for i in $(seq 1 "$BENCH_CHECK_TIMEOUT"); do
        if last_err=$(./check 2>&1 >/dev/null); then
            return 0
        fi
        sleep 1
    done
    echo "bench: ./check did not succeed within ${BENCH_CHECK_TIMEOUT}s" >&2
    if [ -n "$last_err" ]; then
        echo "bench: last ./check stderr was:" >&2
        printf '%s\n' "$last_err" | sed 's/^/    /' >&2
    fi
    return 1
}

# Wait for ./check to start failing — i.e. the system is actually down,
# not merely told to stop. Engines that mmap their data files (Umbra,
# Hyper, etc.) keep the OS pagecache pinned until the process is gone,
# so we have to wait before drop_caches has any effect. Times out after
# 60s and proceeds anyway.
bench_wait_stopped() {
    local i
    for i in $(seq 1 60); do
        if ! ./check >/dev/null 2>&1; then
            return 0
        fi
        sleep 1
    done
    echo "bench: system did not stop within 60s; proceeding anyway" >&2
    return 0
}

bench_flush_caches() {
    sync
    echo 3 | sudo tee /proc/sys/vm/drop_caches >/dev/null
    # Per-system hook for caches the kernel can't drop.
    if [ -x ./flush-caches ]; then
        ./flush-caches >/dev/null 2>&1 || true
    fi
}

bench_install() {
    ./install
    # Flush the installation's writeback here, where nothing is measured.
    # Unpacking packages, Docker images and binaries leaves dirty pages
    # behind, and whoever calls sync next pays for writing them out — which
    # used to be the sync at the end of bench_load, charging an install to
    # Load time. See the comment in bench_download.
    sync
}

bench_start() {
    # Tolerate non-zero exit from ./start: many engines' start commands return
    # non-zero when the server is already up but leave the system in the
    # desired state. The check loop is the authoritative readiness signal.
    #
    # Silence ./start: many daemons (clickhouse-server, postgres, ...) print
    # progress lines to stdout/stderr that would otherwise interleave with
    # the parseable [t1,t2,t3]/Load time/Data size lines in the benchmark log.
    ./start >/dev/null 2>&1 || true
    bench_check_loop
}

bench_stop() {
    # Silence ./stop for the same reason as ./start.
    ./stop >/dev/null 2>&1
}

bench_download() {
    if [ -z "$BENCH_DOWNLOAD_SCRIPT" ]; then
        return 0
    fi
    "$LIB_DIR/$BENCH_DOWNLOAD_SCRIPT"
    # Same reasoning as in bench_install, and the effect is much larger here.
    # Fetching and decompressing the dataset leaves tens of GB of dirty pages
    # behind; the next sync writes them out. Until now that next sync was the
    # one at the end of bench_load, so every system paid for its download's
    # writeback inside its measured load window — and paid unevenly, because
    # the volume depends on the input format the system happens to ingest
    # (~70 GB of uncompressed TSV/CSV against ~14 GB of Parquet) rather than
    # on anything the system did. The leftover dirty pages also made the
    # first ./drop_caches cycle slower for the TSV/CSV systems. Syncing here,
    # outside every measured window, keeps Load time about the load.
    sync
}

# Wait for the kernel to finish initializing the root filesystem.
#
# The benchmark VM's root volume is created from the Ubuntu image and grown
# to 500 GB at first boot. ext4 does not zero the inode tables of the new
# block groups at that point; the ext4lazyinit kernel thread does it in the
# background afterwards. On a 500 GB gp2 root that is ~16.7 GB of writes
# (65,404,928 inodes x 256 bytes), issued at ~60 MB/s, and it finishes about
# 280 s after boot on c8g.4xlarge. gp2 gives a 500 GB volume 250 MB/s in
# total, so while the thread runs it takes about a quarter of the disk away
# from whatever else is writing.
#
# Whether a system's load overlaps it therefore depends on how long its
# install and download took, not on anything the system does: a small
# binary plus the 14 GB Parquet file reaches ./load while the thread is
# still running, while a large install or the 75 GB TSV reaches it after.
# On c8g.4xlarge the Parquet download ends ~210 s after boot, so a short
# install leaves roughly a minute of the thread, several GB of writes,
# inside the measured load window. Waiting here,
# after the download and before the timer, keeps Load time about the load,
# for the same reason bench_install and bench_download sync.
#
# The wait is bounded, costs nothing where there is no such thread (any
# other filesystem, or an already initialized one), and is reported in the
# log.
bench_wait_fs_init() {
    local waited=0 limit=900
    while [ "$waited" -lt "$limit" ]; do
        if ! grep -qsx 'ext4lazyinit' /proc/[0-9]*/comm; then
            break
        fi
        sleep 5
        waited=$((waited + 5))
    done
    if [ "$waited" -gt 0 ]; then
        echo "bench: waited ${waited}s for ext4lazyinit to finish before the load" >&2
    fi
}

bench_load() {
    local start_t end_t
    start_t=$(date +%s.%N)
    ./load
    # Force a sync inside the measured window: ingest writers (postgres
    # COPY, ClickHouse INSERT, DuckDB CTAS, etc.) hand back well before
    # their pages have hit disk, and individual per-system load scripts
    # were inconsistent about doing it themselves. Without this the first
    # cold query then pays the writeback as if it were query work, which
    # is unfair to the systems whose load script DID call sync. Doing it
    # here once, for everyone, makes load_time the honest "data is on
    # disk" wall-clock and removes the per-system inconsistency.
    sync
    end_t=$(date +%s.%N)
    # Print "Load time: <secs>" matching the existing log shape that
    # play.clickhouse.com expects.
    awk -v s="$start_t" -v e="$end_t" 'BEGIN { printf "Load time: %.3f\n", e - s }'

    # Defense against silent partial loads. Several DBs (umbra, mysql,
    # postgres, mongodb, cratedb) survive an earlyoom / kernel-OOM kill
    # mid-COPY by restarting and exposing a half-empty table; queries
    # then run in microseconds against a near-empty result set and the
    # run looks green. Catch this here, before we fire 43 meaningless
    # query iterations:
    #
    #   1. Re-run ./check — confirms the server is still up.
    #   2. Run ./data-size — confirms enough bytes actually landed on
    #      disk. ClickBench's hits dataset compresses to >5 GB on every
    #      system in the catalog, so anything smaller is partial.
    #
    # bench_main calls ./data-size again later to log the value; we
    # don't cache the number here because some systems (those that
    # accumulate background compaction or merge files post-load) report
    # a meaningfully different size by the time queries finish.
    if ! ./check >/dev/null 2>&1; then
        echo "bench: ./check failed after ./load — server crashed mid-load?" >&2
        return 1
    fi

    local size
    size=$(./data-size 2>/dev/null || echo 0)
    if ! [[ "$size" =~ ^[0-9]+$ ]] || [ "$size" -lt 5000000000 ]; then
        echo "bench: data-size after load is '${size}' (<5 GB)" >&2
        echo "bench: ClickBench's hits dataset doesn't fit in <5 GB on any" >&2
        echo "bench: system in the catalog; treating this as a partial load" >&2
        echo "bench: (likely an OOM kill mid-COPY)." >&2
        return 1
    fi
}

# Prints the timing from the stderr of ./query, or nothing if there is none,
# which means the query has failed even if ./query exited with zero.
#
# The query script's contract is "fractional seconds on the last line", but
# several systems (pyspark, JVM-based ones, anything that prints
# SparkSession shutdown lines after the measurement) emit additional log
# noise after the timing, so plain `tail -n1` was reading "Stopping
# SparkContext" or similar and producing all-null result rows. Pull the LAST
# numeric-looking line instead.
#
# Spark also prints its console progress bar with carriage returns instead
# of newlines:
#     [Stage 1:>... (0 + 96) / 111]\r\r   spaces   \r{timing}\n
# so the timing ends up on the same logical line as the progress bar, and
# the strict ^number$ regex misses it. Translating \r to \n splits those
# updates into their own lines and the timing stands alone for matching.
bench_extract_timing() {
    printf '%s\n' "$1" | tr '\r' '\n' | grep -E '^[0-9]+(\.[0-9]+)?$' | tail -n1
}

# Run a single query script and emit a single JSON-array `[t1,t2,t3],` line.
# Per-try timing is also appended to result.csv as `<num>,<try>,<seconds>`.
bench_run_query() {
    local query="$1"
    local query_num="$2"
    local i raw_stderr exit_code timing
    local load_secs=0
    local results=()
    local timed_out=no

    # Cold-cycle: stop, wait until really stopped, drop_caches, start,
    # check. Order matters: the naive order (flush, then stop) leaves
    # mmap-backed engines (Umbra, DuckDB, Hyper, CedarDB) with their
    # data files pinned by the still-running process, so drop_caches
    # can't evict the pages — the new instance then re-mmaps those
    # same files and the "cold" run reads from a warm page cache.
    # Waiting for ./check to fail before flushing makes the cold run
    # actually cold even when ./stop returns before the process is
    # fully gone.
    #
    # BENCH_RESTARTABLE=no skips the stop/wait/start/check dance: those
    # scripts are no-ops for embedded-CLI systems and bench_wait_stopped
    # would otherwise burn its full 60s timeout on every query (./check
    # never starts failing because nothing was actually running).
    if [ "$BENCH_RESTARTABLE" = "yes" ]; then
        ./stop >/dev/null 2>&1 || true
        bench_wait_stopped
        bench_flush_caches
        ./start >/dev/null 2>&1 || true
        bench_check_loop
    else
        bench_flush_caches
    fi

    if [ "$BENCH_DURABLE" != "yes" ]; then
        # In-process server: data lived in process memory and was wiped
        # by the restart above. Re-run ./load so subsequent queries have
        # something to hit, and roll its wall-clock into the first try
        # below — without that, the cold number would be a warm query
        # against a freshly-loaded RAM dataset and not reflect the real
        # cold-from-source cost.
        local load_start load_end
        load_start=$(date +%s.%N)
        ./load >/dev/null 2>&1
        load_end=$(date +%s.%N)
        load_secs=$(awk -v s="$load_start" -v e="$load_end" 'BEGIN{printf "%.6f", e - s}')
    fi

    for i in $(seq 1 "$BENCH_TRIES"); do
        # An earlier try ran past BENCH_QUERY_TIMEOUT — see the env docs at
        # the top. Record the rest of the tries as null without running them.
        if [ "$timed_out" = "yes" ]; then
            results+=("null")
            echo "${query_num},${i},null" >> result.csv
            continue
        fi

        # The query script's contract: stdout = result, stderr's last line =
        # fractional seconds, exit 0 on success.
        raw_stderr=$(printf '%s\n' "$query" | "${query_timeout_cmd[@]}" ./query 2>&1 >/dev/null) && exit_code=0 || exit_code=$?

        # 124 is timeout(1)'s "the command timed out". A ./query that exited
        # 124 on its own account would be misreported as a timeout; none of
        # them do, and the consequence is only that we skip its retries.
        if [ "$BENCH_QUERY_TIMEOUT" -gt 0 ] && [ "$exit_code" -eq 124 ]; then
            timed_out=yes
            echo "bench: query ${query_num} exceeded BENCH_QUERY_TIMEOUT=${BENCH_QUERY_TIMEOUT}s;" >&2
            echo "bench: recording null for all ${BENCH_TRIES} tries and moving on" >&2
        fi

        if [ "$exit_code" -eq 0 ]; then
            timing=$(bench_extract_timing "$raw_stderr")
            [ -z "$timing" ] && timing="null"
        else
            timing="null"
            printf '%s\n' "$raw_stderr" >&2
        fi
        # Cold try (i=1) on a non-durable system: roll the ./load
        # wall-clock into the recorded timing.
        if [ "$i" -eq 1 ] && [ "$BENCH_DURABLE" != "yes" ] && [ "$timing" != "null" ]; then
            timing=$(awk -v t="$timing" -v l="$load_secs" 'BEGIN{printf "%.3f", t + l}')
        fi
        results+=("$timing")
        echo "${query_num},${i},${timing}" >> result.csv
    done

    # Emit "[t1,t2,t3]," for compatibility with the existing log format.
    local out="["
    local j
    for j in "${!results[@]}"; do
        out+="${results[$j]}"
        if [ "$j" -lt $((${#results[@]} - 1)) ]; then
            out+=","
        fi
    done
    out+="],"
    echo "$out"
}

# The current time in microseconds since the epoch, in BENCH_NOW_US. Called
# without a command substitution, it does not fork: EPOCHREALTIME is kept by
# bash itself (5.0+), so the timestamps around a measured command cost
# microseconds. Its decimal separator follows the locale; drop it, whatever it
# is.
bench_now_us() {
    if [ -z "${EPOCHREALTIME:-}" ]; then
        echo "bench: EPOCHREALTIME is unset, bash 5.0+ is required" >&2
        return 1
    fi
    BENCH_NOW_US="${EPOCHREALTIME//[^0-9]/}"
}

# Microseconds as seconds with three decimals.
bench_format_us() {
    local ms=$((($1 + 500) / 1000))
    printf '%d.%03d' $((ms / 1000)) $((ms % 1000))
}

# One cold startup of a client-server system, from launching ./start until
# the server answers ./check. Sets BENCH_STARTUP_US, or leaves it empty if the
# startup could not be measured.
#
# ./start runs in the background while ./check is polled every 10 ms from the
# moment it was launched, because about a third of the start scripts wait for
# readiness themselves with a loop of `sleep 1` (or longer), which would
# round the measurement up to their polling interval.
#
# ./check includes the startup of its client and the round trip of a trivial
# query. With s_k the moment the first successful ./check was launched and
# e_k the moment it returned, the server became ready between the connection
# attempt of the previous ./check and that of the successful one, at about
# s_k + (client startup) = e_k - (the duration of ./check against a running
# server). The latter is measured right after, as the minimum of three runs,
# and subtracted. This is an upper bound; the lower one is the same moment of
# the previous, failed ./check, launched at s_{k-1}. The reported value is
# the middle of the interval, with the error of at most a half of it, which
# is a half of the duration of a failed ./check plus 5 ms. Both are printed
# to the log; for a client that fails fast on a refused connection the error
# is about 10 ms.
bench_startup_server_try() {
    BENCH_STARTUP_US=""

    ./stop >/dev/null 2>&1 || true
    bench_wait_stopped
    if ./check >/dev/null 2>&1; then
        echo "bench: startup: ./check still succeeds after ./stop, cannot measure the startup" >&2
        return 0
    fi
    bench_flush_caches

    local t0 s prev_s e deadline start_pid ready=0
    bench_now_us; t0=$BENCH_NOW_US
    ./start </dev/null >/dev/null 2>&1 &
    start_pid=$!
    deadline=$((t0 + BENCH_CHECK_TIMEOUT * 1000000))
    prev_s=$t0
    while :; do
        bench_now_us; s=$BENCH_NOW_US
        if ./check </dev/null >/dev/null 2>&1; then
            bench_now_us; e=$BENCH_NOW_US
            ready=1
            break
        fi
        [ "$s" -ge "$deadline" ] && break
        prev_s=$s
        sleep 0.01
    done
    # ./start may still be finishing its own readiness loop or setup.
    wait "$start_pid" || true

    if [ "$ready" -eq 0 ]; then
        echo "bench: startup: ./check did not succeed within ${BENCH_CHECK_TIMEOUT}s" >&2
        return 0
    fi

    local i a b warm=""
    for i in 1 2 3; do
        bench_now_us; a=$BENCH_NOW_US
        if ! ./check </dev/null >/dev/null 2>&1; then
            echo "bench: startup: ./check failed right after a successful one" >&2
            return 0
        fi
        bench_now_us; b=$BENCH_NOW_US
        if [ -z "$warm" ] || [ $((b - a)) -lt "$warm" ]; then
            warm=$((b - a))
        fi
    done

    local gap=$((s - prev_s))
    BENCH_STARTUP_US=$((e - t0 - warm - gap / 2))
    [ "$BENCH_STARTUP_US" -lt 0 ] && BENCH_STARTUP_US=0
    echo "bench: startup: ready after $(bench_format_us "$BENCH_STARTUP_US") ± $(bench_format_us $((gap / 2))) s" \
        "(the first successful ./check returned after $(bench_format_us $((e - t0))) s," \
        "./check takes $(bench_format_us "$warm") s on a running server)" >&2
}

# One cold startup of an embedded system: the wall-clock time of running a
# trivial query (BENCH_STARTUP_QUERY) with ./query in a new process, after
# dropping the caches. This is the time from the process startup to the
# result, including opening the database. The query must succeed by the same
# criterion as in the main run (exit code zero and a timing line). Sets
# BENCH_STARTUP_US, or leaves it empty if the query has failed.
bench_startup_embedded_try() {
    BENCH_STARTUP_US=""
    bench_flush_caches

    local t0 e raw_stderr exit_code
    bench_now_us; t0=$BENCH_NOW_US
    raw_stderr=$(printf '%s\n' "$BENCH_STARTUP_QUERY" | ./query 2>&1 >/dev/null) && exit_code=0 || exit_code=$?
    bench_now_us; e=$BENCH_NOW_US

    if [ "$exit_code" -ne 0 ] || [ -z "$(bench_extract_timing "$raw_stderr")" ]; then
        echo "bench: startup: the query '${BENCH_STARTUP_QUERY}' has failed:" >&2
        printf '%s\n' "$raw_stderr" | tail -n 20 | sed 's/^/    /' >&2
        return 0
    fi
    BENCH_STARTUP_US=$((e - t0))
    echo "bench: startup: '${BENCH_STARTUP_QUERY}' took $(bench_format_us "$BENCH_STARTUP_US") s" >&2
}

# Startup time: how long a cold system takes to become ready, with the data
# loaded. For a client-server system (BENCH_RESTARTABLE=yes), from launching
# ./start to accepting connections and answering ./check; for an embedded one,
# from starting a process to the result of a trivial query. Each try starts
# from dropped caches; the median of BENCH_STARTUP_TRIES tries is reported as
# "Startup time: <seconds>", or "Startup time: null" if any try failed.
#
# Leaves a client-server system running.
bench_startup_time() {
    if [ "$BENCH_STARTUP_TRIES" -le 0 ]; then
        echo "Startup time: null"
        return 0
    fi

    local i values=()
    for i in $(seq 1 "$BENCH_STARTUP_TRIES"); do
        if [ "$BENCH_RESTARTABLE" = "yes" ]; then
            bench_startup_server_try
        else
            bench_startup_embedded_try
        fi
        if [ -z "$BENCH_STARTUP_US" ]; then
            echo "Startup time: null"
            return 0
        fi
        values+=("$BENCH_STARTUP_US")
    done

    local sorted
    mapfile -t sorted < <(printf '%s\n' "${values[@]}" | sort -n)
    echo "Startup time: $(bench_format_us "${sorted[$(((${#sorted[@]} - 1) / 2))]}")"
}

# Prints the process groups of the given processes and of all their
# descendants, one per line, for bench_concurrent_qps to kill what its
# workers have started. The given processes are expected to be the leaders
# of their own groups (background jobs started under `set -m`), so their
# groups are printed even if the leaders are already gone. The group of the
# calling shell is never printed.
bench_process_groups() {
    local self
    self=$(ps -o pgid= -p $$)
    ps -e -o pid=,ppid=,pgid= | awk -v roots="$*" -v self="$self" '
        BEGIN {
            n = split(roots, r, " ")
            for (i = 1; i <= n; i++) {
                tree[r[i]] = 1
                groups[r[i]] = 1
            }
        }
        { parent[$1] = $2; group[$1] = $3 }
        END {
            do {
                grown = 0
                for (p in parent) {
                    if (!(p in tree) && (parent[p] in tree)) {
                        tree[p] = 1
                        grown = 1
                    }
                }
            } while (grown)
            for (p in tree) {
                if (p in group) {
                    groups[group[p]] = 1
                }
            }
            for (g in groups) {
                if (g + 0 > 1 && g + 0 != self + 0) {
                    print g
                }
            }
        }'
}

# Concurrent-QPS sustained-throughput test. Runs after the cold/warm sweep
# from a freshly-restarted server (we cold-cycle once more before counting
# so the test doesn't inherit whatever caches the last bench_run_query
# happened to leave). N workers (default 10) each cycle through a
# different permutation of the query index list for D seconds (default
# 600); the permutation depends only on (BENCH_CONCURRENT_SEED,
# connection_id) so two different systems run the same query order on the
# same connection — fair cross-system comparison rather than every
# system rolling a fresh shuffle.
#
# A side watchdog polls ./check every 5 s. If the system dies mid-test the
# watchdog stops+starts it (and ./load for DURABLE=no) without halting the
# workers — they keep firing queries (counting errors against the dead
# server, then successes once it's back). QPS is therefore still the
# honest "successful queries / wall window"; only completely-zero
# successes (e.g. the engine never came back) end up as "null".
#
# Swap guard: N independent processes of a single-process engine (each
# sized for the whole machine) can oversubscribe RAM, and the window then
# measures how fast the box pages rather than query throughput (issue
# #946). The main shell samples the swap-in counter every 5 s; if the rate
# stays above BENCH_CONCURRENT_SWAP_LIMIT MiB/s for
# BENCH_CONCURRENT_SWAP_WINDOW seconds, the workers and the watchdog are
# killed and the test is recorded as null.
#
# Emits two lines that sink.parser pulls into sink.results:
#   Concurrent QPS: <N.NNN>          successful queries / window length
#   Concurrent error ratio: <0.NNN>  errored queries / total attempted
bench_concurrent_qps() {
    local connections="${BENCH_CONCURRENT_CONNECTIONS}"
    local duration="${BENCH_CONCURRENT_DURATION}"
    local seed="${BENCH_CONCURRENT_SEED}"

    # Duration 0 means the test is disabled. Emit null and skip the restart,
    # cache flush, and worker setup entirely.
    if [ "$duration" -le 0 ]; then
        echo "Concurrent QPS: null"
        echo "Concurrent error ratio: null"
        return 0
    fi

    # Read the same query file that bench_run_query consumed.
    local queries=() q
    while IFS= read -r q || [ -n "$q" ]; do
        [ -z "$q" ] && continue
        queries+=("$q")
    done < "$BENCH_QUERIES_FILE"
    local nq=${#queries[@]}

    if [ "$nq" -eq 0 ]; then
        echo "Concurrent QPS: null"
        echo "Concurrent error ratio: null"
        return 0
    fi

    # Fresh restart before the throughput window starts. Mirrors the
    # BENCH_RESTARTABLE handling in bench_run_query.
    if [ "$BENCH_RESTARTABLE" = "yes" ]; then
        ./stop >/dev/null 2>&1 || true
        bench_wait_stopped
        bench_flush_caches
        ./start >/dev/null 2>&1 || true
        bench_check_loop
    else
        bench_flush_caches
    fi
    if [ "$BENCH_DURABLE" != "yes" ]; then
        ./load >/dev/null 2>&1 || true
    fi

    local stats_dir
    stats_dir=$(mktemp -d)
    local deadline=$(($(date +%s) + duration))

    # Job control puts the watchdog and every worker in its own process
    # group, so the swap guard can kill each one together with the ./query
    # (and client/engine) processes it has spawned. Job control also stops
    # bash from pointing the background jobs' stdin at /dev/null, so do it
    # explicitly.
    set -m
    local pids=()

    # Watchdog: poll ./check; if the system goes down mid-test, bring it
    # back up without telling the workers. Workers keep firing through
    # the outage — errors during the dead window count toward
    # `Concurrent error ratio`, successes after the revive count toward
    # `Concurrent QPS`. The watchdog's own loop exits when the deadline
    # passes, so `wait` below collects it naturally.
    (
        while [ "$(date +%s)" -lt "$deadline" ]; do
            sleep 5
            if ! ./check >/dev/null 2>&1; then
                ./stop >/dev/null 2>&1 || true
                ./start >/dev/null 2>&1 || true
                local i
                for i in $(seq 1 60); do
                    ./check >/dev/null 2>&1 && break
                    sleep 1
                done
                if [ "$BENCH_DURABLE" != "yes" ]; then
                    ./load >/dev/null 2>&1 || true
                fi
            fi
        done
    ) < /dev/null &
    pids+=($!)

    local c
    for c in $(seq 1 "$connections"); do
        (
            # Deterministic per-connection permutation. The seed combines
            # BENCH_CONCURRENT_SEED with the connection index via SHA-256
            # so cross-version Python hash randomization can't shift it —
            # connection 3 on clickhouse must hit the exact same query
            # order as connection 3 on duckdb for the numbers to be
            # comparable.
            local perm
            mapfile -t perm < <(SEED="$seed" CONN="$c" NQ="$nq" python3 - <<'PY'
import hashlib, os, random
seed_str = f"{os.environ['SEED']}-{os.environ['CONN']}"
seed_int = int.from_bytes(hashlib.sha256(seed_str.encode()).digest()[:8], 'big')
r = random.Random(seed_int)
xs = list(range(int(os.environ['NQ'])))
r.shuffle(xs)
print('\n'.join(map(str, xs)))
PY
)

            # A system may supply its own worker (BENCH_CONCURRENT_WORKER)
            # that keeps one connection open for the whole window instead of
            # forking ./query per query. It gets this connection's query
            # order on stdin and the deadline as its argument, and prints
            # "<ok> <err>".
            if [ -n "$BENCH_CONCURRENT_WORKER" ]; then
                local ordered=()
                for qi in "${perm[@]}"; do
                    ordered+=("${queries[$qi]}")
                done
                local worker_out
                if ! worker_out=$(printf '%s\n' "${ordered[@]}" \
                    | "$BENCH_CONCURRENT_WORKER" "$deadline"); then
                    # No stats file: the whole result becomes null rather
                    # than silently undercounting.
                    echo "bench: concurrent worker $c failed" >&2
                elif ! [[ "$worker_out" =~ ^[0-9]+\ [0-9]+$ ]]; then
                    echo "bench: concurrent worker $c printed '$worker_out'" \
                        "instead of '<successful> <failed>'" >&2
                else
                    printf '%s\n' "$worker_out" > "$stats_dir/$c"
                fi
                exit 0
            fi

            local ok=0 err=0 idx=0 qi q_text raw_stderr
            while [ "$(date +%s)" -lt "$deadline" ]; do
                qi="${perm[$idx]}"
                q_text="${queries[$qi]}"
                # Same success criterion as bench_run_query: some query
                # scripts exit with zero on errors, and the error would
                # count as a (very fast) successful query.
                #
                # Honour BENCH_QUERY_TIMEOUT here too: without it a worker
                # that draws a query the engine can't finish blocks past the
                # deadline, and `wait` below hangs with it. A capped query
                # counts as an error, which is the honest reading — the
                # engine did not answer.
                if raw_stderr=$(printf '%s\n' "$q_text" | "${query_timeout_cmd[@]}" ./query 2>&1 >/dev/null) \
                    && [ -n "$(bench_extract_timing "$raw_stderr")" ]; then
                    ok=$((ok + 1))
                else
                    err=$((err + 1))
                fi
                idx=$(( (idx + 1) % nq ))
            done
            printf '%s %s\n' "$ok" "$err" > "$stats_dir/$c"
        ) < /dev/null &
        pids+=($!)
    done
    set +m

    local thrashing=0
    if [ "$BENCH_CONCURRENT_SWAP_LIMIT" -gt 0 ]; then
        local page_size limit_pages_per_sec strikes=0 needed_strikes
        local prev_pages prev_time cur_pages cur_time p alive
        page_size=$(getconf PAGESIZE)
        limit_pages_per_sec=$((BENCH_CONCURRENT_SWAP_LIMIT * 1024 * 1024 / page_size))
        needed_strikes=$(( (BENCH_CONCURRENT_SWAP_WINDOW + 4) / 5 ))
        # A window of 0 still needs one sample above the limit: with zero
        # strikes needed, the first sample would end the test even on a
        # machine that does not swap at all.
        if [ "$needed_strikes" -lt 1 ]; then
            needed_strikes=1
        fi
        prev_pages=$(awk '$1 == "pswpin" { print $2 }' /proc/vmstat)
        prev_time=$(date +%s)
        while :; do
            alive=0
            for p in "${pids[@]:1}"; do
                if kill -0 "$p" 2>/dev/null; then
                    alive=1
                    break
                fi
            done
            [ "$alive" -eq 1 ] || break
            sleep 5
            cur_pages=$(awk '$1 == "pswpin" { print $2 }' /proc/vmstat)
            cur_time=$(date +%s)
            if [ "$cur_time" -gt "$prev_time" ] \
                && [ $(( (cur_pages - prev_pages) / (cur_time - prev_time) )) -gt "$limit_pages_per_sec" ]; then
                strikes=$((strikes + 1))
            else
                strikes=0
            fi
            prev_pages=$cur_pages
            prev_time=$cur_time
            if [ "$strikes" -ge "$needed_strikes" ]; then
                thrashing=1
                break
            fi
        done
    fi

    if [ "$thrashing" -eq 1 ]; then
        echo "Concurrent QPS test terminated: swap-in above ${BENCH_CONCURRENT_SWAP_LIMIT} MiB/s for ${BENCH_CONCURRENT_SWAP_WINDOW} s" >&2
        # Killing the process group of every job is not enough: under
        # BENCH_QUERY_TIMEOUT every ./query runs below timeout(1), which
        # moves it into a process group of its own, and the query would
        # outlive its worker and keep the machine paging. So kill the
        # groups of all the descendants as well. The jobs are stopped
        # first, so that no worker starts another query between the
        # snapshot of the process tree and the kill.
        local groups g
        for p in "${pids[@]}"; do
            kill -STOP -- "-$p" 2>/dev/null || true
        done
        groups=$(bench_process_groups "${pids[@]}")
        for g in $groups; do
            kill -TERM -- "-$g" 2>/dev/null || true
        done
        # A stopped process acts on SIGTERM only after it is continued.
        for g in $groups; do
            kill -CONT -- "-$g" 2>/dev/null || true
        done
        sleep 5
        for g in $groups; do
            kill -KILL -- "-$g" 2>/dev/null || true
        done
    fi
    wait

    if [ "$thrashing" -eq 1 ]; then
        rm -rf "$stats_dir"
        echo "Concurrent QPS: null"
        echo "Concurrent error ratio: null"
        return 0
    fi

    local total_ok=0 total_err=0 ok err workers_done
    workers_done=$(find "$stats_dir" -type f | wc -l)
    for f in "$stats_dir"/*; do
        [ -f "$f" ] || continue
        read -r ok err < "$f"
        total_ok=$((total_ok + ok))
        total_err=$((total_err + err))
    done
    rm -rf "$stats_dir"

    local qps err_ratio
    if [ "$total_ok" -eq 0 ] || [ "$workers_done" -ne "$connections" ]; then
        # Watchdog never managed to bring the system back up, or no query
        # ever succeeded, or a BENCH_CONCURRENT_WORKER failed — record as
        # null per spec.
        qps="null"
    else
        qps=$(awk -v ok="$total_ok" -v d="$duration" 'BEGIN{printf "%.3f", ok/d}')
    fi
    local total=$((total_ok + total_err))
    if [ "$total" -eq 0 ] || [ "$workers_done" -ne "$connections" ]; then
        err_ratio="null"
    else
        err_ratio=$(awk -v e="$total_err" -v t="$total" 'BEGIN{printf "%.3f", e/t}')
    fi

    echo "Concurrent QPS: $qps"
    echo "Concurrent error ratio: $err_ratio"
}

bench_main() {
    bench_install
    bench_start

    bench_download
    bench_wait_fs_init
    bench_load

    # After the load, so that the startup includes opening the loaded data.
    # Every query below starts from its own restart, so it does not matter
    # in which state this leaves the system.
    bench_startup_time

    : > result.csv
    local query_num=1
    while IFS= read -r query || [ -n "$query" ]; do
        # Skip empty lines.
        [ -z "$query" ] && continue
        bench_run_query "$query" "$query_num"
        query_num=$((query_num + 1))
    done < "$BENCH_QUERIES_FILE"

    # data-size may need the server up (e.g. ClickHouse queries system.tables,
    # pandas hits the HTTP server), so report it before stopping.
    echo -n "Data size: "
    ./data-size

    # Sustained-throughput probe under N concurrent connections. Restarts
    # the system internally so the window starts from a known cold state;
    # if the engine dies during the window the side watchdog brings it
    # back up without halting the workers.
    bench_concurrent_qps

    bench_stop || true

    # BENCH_DURABLE=no systems keep hits.parquet around between cold
    # queries so each restart can re-./load it. Tidy up the source data
    # here instead of in the per-system load scripts (which used to do
    # rm -f hits.parquet right after the first load).
    if [ "$BENCH_DURABLE" != "yes" ]; then
        rm -f hits.parquet hits_*.parquet hits.tsv hits.tsv.gz hits.json.gz
        sync
    fi
}

# Only run the full flow when executed directly (or via `exec`). Sourcing the
# file (e.g. for testing individual functions) won't trigger bench_main.
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    bench_main
fi
