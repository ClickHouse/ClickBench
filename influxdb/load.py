#!/usr/bin/env python3
"""Load hits.tsv into InfluxDB 3 Core with line protocol over HTTP.

InfluxDB stores data in blocks of 10 minutes of the row timestamp, and writes a
block to Parquet only after rows of a later block arrive. So the timestamp of a
row is synthetic: row i gets TS_BASE + i * TS_STEP, which puts BLOCK_ROWS rows in
every block. The blocks are loaded one after another, so each one becomes one
Parquet file, and the time ranges of the files do not overlap. See README.md.
"""

import http.client
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from itertools import islice
from urllib.parse import urlencode

HOST, PORT, DB = "127.0.0.1", 8181, "hits"
TOTAL_ROWS = int(os.environ.get("TOTAL_ROWS", 99997497))

BLOCK_NS = 600 * 10**9  # the default --gen1-duration, 10 minutes
BLOCK_ROWS = 500_000  # 200 blocks; a query may read at most 432 files
TS_STEP = BLOCK_NS // BLOCK_ROWS
TS_BASE = 1_577_836_800 * 10**9  # 2020-01-01, the start of a block

BATCH_ROWS = 2000  # about 3 MB; the server accepts up to 10 MiB
# A write returns only after the next WAL flush, about a second later. So a block
# of 250 batches takes at least 250 / WRITERS flushes. The writers are threads,
# because they only wait; the rows are encoded in one process per CPU core.
WRITERS = 96
ENCODERS = min(os.cpu_count(), 32)

# The columns of hits.tsv in order; "s" is a string, "i" is an integer.
COLUMNS = """
WatchID:i JavaEnable:i Title:s GoodEvent:i EventTime:s EventDate:s CounterID:i ClientIP:i RegionID:i
UserID:i CounterClass:i OS:i UserAgent:i URL:s Referer:s IsRefresh:i RefererCategoryID:i
RefererRegionID:i URLCategoryID:i URLRegionID:i ResolutionWidth:i ResolutionHeight:i
ResolutionDepth:i FlashMajor:i FlashMinor:i FlashMinor2:s NetMajor:i NetMinor:i UserAgentMajor:i
UserAgentMinor:s CookieEnable:i JavascriptEnable:i IsMobile:i MobilePhone:i MobilePhoneModel:s
Params:s IPNetworkID:i TraficSourceID:i SearchEngineID:i SearchPhrase:s AdvEngineID:i IsArtifical:i
WindowClientWidth:i WindowClientHeight:i ClientTimeZone:i ClientEventTime:s SilverlightVersion1:i
SilverlightVersion2:i SilverlightVersion3:i SilverlightVersion4:i PageCharset:s CodeVersion:i
IsLink:i IsDownload:i IsNotBounce:i FUniqID:i OriginalURL:s HID:i IsOldCounter:i IsEvent:i
IsParameter:i DontCountHits:i WithHash:i HitColor:s LocalEventTime:s Age:i Sex:i Income:i
Interests:i Robotness:i RemoteIP:i WindowName:i OpenerName:i HistoryLength:i BrowserLanguage:s
BrowserCountry:s SocialNetwork:s SocialAction:s HTTPError:i SendTiming:i DNSTiming:i ConnectTiming:i
ResponseStartTiming:i ResponseEndTiming:i FetchTiming:i SocialSourceNetworkID:i SocialSourcePage:s
ParamPrice:i ParamOrderID:s ParamCurrency:s ParamCurrencyID:i OpenstatServiceName:s
OpenstatCampaignID:s OpenstatAdID:s OpenstatSourceID:s UTMSource:s UTMMedium:s UTMCampaign:s
UTMContent:s UTMTerm:s FromTag:s HasGCLID:i RefererHash:i URLHash:i CLID:i
""".split()
NUM_COLUMNS = len(COLUMNS)
STRING_COLUMNS = [i for i, c in enumerate(COLUMNS) if c.endswith(":s")]
# DataFusion folds unquoted identifiers to lowercase, so the names are lowercase.
# Example: 'hits watchid=%si,javaenable=%si,title="%s",... %d\n'
ROW_FORMAT = (
    "hits "
    + ",".join(
        name.lower() + ('="%s"' if kind == "s" else "=%si")
        for name, kind in (c.split(":") for c in COLUMNS)
    )
    + " %d\n"
)

TSV_ESCAPE = re.compile(r"\\(.)", re.DOTALL)
TSV_ESCAPES = {"b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v", "0": "\0"}

local = threading.local()


def request(path, body):
    if not hasattr(local, "connection"):
        local.connection = http.client.HTTPConnection(HOST, PORT, timeout=600)
    local.connection.request("POST", path, body)
    response = local.connection.getresponse()
    data = response.read()
    if response.status >= 300:
        raise RuntimeError(f"{path}: HTTP {response.status}: {data[:1000]!r}")
    return data


def write(body):
    # Without accept_partial=false, the server drops the bad lines of a batch and
    # stores the others.
    params = {"db": DB, "precision": "nanosecond", "accept_partial": "false"}
    request("/api/v3/write_lp?" + urlencode(params), body)


def encode(lines, first_row):
    out = []
    for i, line in enumerate(lines, first_row):
        fields = line.decode("utf-8", "replace").rstrip("\n").split("\t")
        if len(fields) != NUM_COLUMNS:
            raise ValueError(f"row {i}: {len(fields)} columns instead of {NUM_COLUMNS}")
        for c in STRING_COLUMNS:
            value = fields[c]
            if "\\" in value:
                value = TSV_ESCAPE.sub(lambda m: TSV_ESCAPES.get(m[1], m[1]), value)
            # Line protocol escapes only the backslash and the double quote.
            fields[c] = value.replace("\\", "\\\\").replace('"', '\\"')
        out.append(ROW_FORMAT % (*fields, TS_BASE + i * TS_STEP))
    return "".join(out).encode()


def encode_and_write(encoders, lines, first_row):
    write(encoders.submit(encode, lines, first_row).result())


def rows_in_parquet():
    query = "SELECT SUM(row_count) AS n FROM system.parquet_files WHERE table_name = 'hits'"
    body = json.dumps({"db": DB, "q": query, "format": "json"})
    return json.loads(request("/api/v3/query_sql", body))[0].get("n") or 0


def flush():
    """Wait until every row of hits is in Parquet files.

    InfluxDB has no command for it, and a restart does not do it either: the last
    blocks would stay in the WAL, and every start would read them back into memory.
    Rows of a later block make the server write them. They go to another table, one
    per WAL flush, because the server decides by the number of WAL files.
    """
    marker_ts = TS_BASE + (TOTAL_ROWS // BLOCK_ROWS + 1) * BLOCK_NS
    for i in range(600):
        write(f"flush_marker n={i}i {marker_ts + i}\n".encode())
        rows = rows_in_parquet()
        if rows >= TOTAL_ROWS:
            break
    if rows != TOTAL_ROWS:
        sys.exit(f"{rows} rows are in Parquet files instead of {TOTAL_ROWS}")


def main():
    start = time.monotonic()
    row = 0
    with (
        open(sys.argv[1], "rb") as f,
        ProcessPoolExecutor(ENCODERS) as encoders,
        ThreadPoolExecutor(WRITERS) as writers,
    ):
        # Start the processes now, because a fork is not safe once the threads run.
        encoders.submit(int).result()
        while row < TOTAL_ROWS:
            # One block. All its writes finish before the next block starts, so no
            # row arrives after its block was written to Parquet.
            futures = []
            block_end = min(row + BLOCK_ROWS, TOTAL_ROWS)
            while row < block_end:
                lines = list(islice(f, min(BATCH_ROWS, block_end - row)))
                if not lines:
                    sys.exit(f"{sys.argv[1]} has only {row} rows instead of {TOTAL_ROWS}")
                futures.append(writers.submit(encode_and_write, encoders, lines, row))
                row += len(lines)
            for future in futures:
                future.result()
            if row % (10 * BLOCK_ROWS) == 0:
                print(f"{row} rows in {time.monotonic() - start:.0f} s", flush=True)
        if f.readline():
            sys.exit(f"{sys.argv[1]} has more than {TOTAL_ROWS} rows")

    flush()
    print(f"{TOTAL_ROWS} rows in Parquet files after {time.monotonic() - start:.0f} s")


if __name__ == "__main__":
    main()
