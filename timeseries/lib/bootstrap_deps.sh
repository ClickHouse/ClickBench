#!/usr/bin/env bash
# Install and verify cloud-init packages for timeseries benchmark hosts.
# Retries apt when the Ubuntu mirror returns a transient error (HTTP 503).
# Sourced/inlined by cloud-init.sh.in before the repository clone.

bench_cloud_dep_packages() {
    printf '%s\n' \
        git curl jq golang-go \
        python3-requests python3-snappy python3-protobuf \
        earlyoom e2fsprogs
}

# apt-get update + install with bounded retries. BENCH_APT_ATTEMPTS (default 5)
# and BENCH_APT_RETRY_DELAY_S (default 30) are overridable for tests.
# Each apt-get call is wrapped in timeout so a hung mirror cannot block forever.
bench_install_cloud_deps() {
    local attempts="${BENCH_APT_ATTEMPTS:-5}"
    local delay="${BENCH_APT_RETRY_DELAY_S:-30}"
    local apt_timeout="${BENCH_APT_TIMEOUT_S:-180}"
    local attempt=1
    local pkgs
    pkgs="$(bench_cloud_dep_packages | tr '\n' ' ')"

    while [ "$attempt" -le "$attempts" ]; do
        if timeout "$apt_timeout" apt-get update -y \
            && timeout "$apt_timeout" apt-get install -y $pkgs \
            && systemctl enable --now earlyoom; then
            return 0
        fi
        echo "deps install attempt ${attempt}/${attempts} failed" >&2
        if [ "$attempt" -eq "$attempts" ]; then
            return 1
        fi
        echo "retrying deps install in ${delay}s" >&2
        sleep "$delay"
        attempt=$((attempt + 1))
    done
    return 1
}

# Fail closed when Python modules or earlyoom are missing after apt claimed success.
bench_verify_cloud_deps() {
    if ! python3 -c 'import requests, snappy, google.protobuf'; then
        echo "required Python modules missing (requests, snappy, google.protobuf)" >&2
        return 1
    fi
    if ! systemctl is-active --quiet earlyoom; then
        echo "earlyoom is not active" >&2
        return 1
    fi
    return 0
}
