#!/bin/bash
set -e

TRIES="${TRIES:-3}"
QUERY_NUM=1

while IFS= read -r query || [ -n "$query" ]; do
    [ -z "$query" ] && continue

    ./stop >/dev/null 2>&1 || true
    sync
    echo 3 | sudo tee /proc/sys/vm/drop_caches >/dev/null
    ./start >/dev/null 2>&1
    for _ in $(seq 1 120); do
        if ./check >/dev/null 2>&1; then
            break
        fi
        sleep 0.2
    done

    echo -n "["
    for i in $(seq 1 "$TRIES"); do
        elapsed=$(printf '%s\n' "$query" | ./query 2>&1 >/dev/null | tail -n1)
        echo -n "${elapsed:-null}"
        [ "$i" -lt "$TRIES" ] && echo -n ","
    done
    echo "],"
    QUERY_NUM=$((QUERY_NUM + 1))
done < queries.sql
