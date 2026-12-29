#!/usr/bin/env python3
"""Creates the `hits` collection and loads ClickBench's NDJSON (plain or gzipped) into it."""
import gzip
import io
import json
import os
import pathlib
import sys
import zipfile
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from itertools import islice

import requests

URL = os.environ.get("SOLR_URL", "http://localhost:8983") + "/solr"
BATCH = 10000
THREADS = int(os.environ.get("LOAD_THREADS", "8"))
TIMEOUT = 900
DATES = ("EventTime", "ClientEventTime", "LocalEventTime")


def call(method, path, **kwargs):
    response = requests.request(method, URL + path, timeout=TIMEOUT, **kwargs)
    if response.status_code != 200:
        sys.exit(f"{method} {path}: HTTP {response.status_code}: {response.text[:2000]}")
    return response


def create_collection():
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        for path in pathlib.Path("conf").iterdir():
            z.write(path, path.name)
    call("POST", "/admin/configs?action=UPLOAD&name=hits&overwrite=true", data=archive.getvalue(),
         headers={"Content-Type": "application/zip"})
    call("GET", "/admin/collections?action=CREATE&name=hits&numShards=1&replicationFactor=1&collection.configName=hits")


def document(number, line):
    doc = json.loads(line)
    doc["id"] = str(number)
    # Solr takes dates as ISO 8601 with a zone; the values in the file are UTC without one.
    for field in DATES:
        doc[field] = doc[field].replace(" ", "T") + "Z"
    doc["EventDate"] += "T00:00:00Z"
    return doc


def send(first, lines):
    docs = [document(first + i, line) for i, line in enumerate(lines)]
    call("POST", "/hits/update", json=docs)
    return len(docs)


def main():
    path = sys.argv[1]
    create_collection()
    sent = 0
    first = 0
    with (gzip.open if path.endswith(".gz") else open)(path, "rb") as f, ThreadPoolExecutor(THREADS) as pool:
        running = set()
        while True:
            lines = list(islice(f, BATCH))
            if lines:
                running.add(pool.submit(send, first, lines))
                first += len(lines)
            if not running:
                break
            # no more batches in memory than there are threads
            if len(running) >= THREADS or not lines:
                done, running = wait(running, return_when=FIRST_COMPLETED)
                for future in done:
                    sent += future.result()
                    print(f"{sent} documents", flush=True)
    call("GET", "/hits/update?commit=true&waitSearcher=true")
    count = call("GET", "/hits/select?q=*:*&rows=0").json()["response"]["numFound"]
    print(f"sent {sent}, searchable {count}")
    if count != sent:
        sys.exit("not every document is searchable")


if __name__ == "__main__":
    main()
