#!/bin/bash
export PGHOST=127.0.0.1 PGPORT=55432 PGUSER=postgres PGDATABASE=postgres
export LC_ALL=C PGDATA="$PWD/.clickbench/data"

sql() {
    psql -X -w -v ON_ERROR_STOP=1 "$@"
}

# A stale pid file must not cause us to signal another process.
running() {
    [ -f server.pid ] && read -r pid < server.pid &&
        [[ $pid =~ ^[0-9]+$ && /proc/$pid/cwd -ef . && $(<"/proc/$pid/comm") == rattled ]]
}
