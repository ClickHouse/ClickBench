#!/usr/bin/env bash
# `clickhouse local` for the data conversion of the other systems (DuckDB, StarRocks, CedarDB):
#
#   ./chlocal.sh --query "SELECT ..."
#
# The binary is the one that prepare-parquet.sh installs into .chlocal/.
#
# Every invocation gets a data directory of its own. The newer versions of `clickhouse local`
# keep their data in one directory in the home directory, under a lock that admits a single
# process, while the conversions run in parallel ("Cannot lock file ... Another server
# instance in same directory is already running"). Their `--tmp` option asks for a temporary
# directory instead, but the older versions do not know it, so the directory is made here and
# given with `--path`, which all of them have.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
dir="$(mktemp -d)" || exit 1
trap 'rm -rf "${dir}"' EXIT
"${HERE}/.chlocal/clickhouse" local --path "${dir}" "$@"
