#!/usr/bin/env python3
"""FastAPI wrapper around polars so it conforms to the ClickBench
install/start/check/stop/load/query interface.

Routes:
    GET  /health     -> 200 OK once the server is up
    POST /load       -> builds a LazyFrame over hits_*.parquet (no
                        collect()) and returns {"elapsed": <seconds>}
    POST /query      -> body: a Python expression. eval()s it against the
                        loaded LazyFrame (`hits`, `pl`, and `date` in scope)
                        and returns {"elapsed": <seconds>}.
    GET  /data-size  -> total on-disk size of hits_*.parquet (the LazyFrame
                        is not materialized so estimated_size doesn't apply)

The /query endpoint takes a Python expression directly rather than an
SQL string mapped to a hardcoded lambda. The workload lives in
queries.sql, one Python expression per line (the filename matches the
cross-system convention; the contents are not SQL).
"""

import glob
import os
import timeit
from datetime import date

import polars as pl
import uvicorn
from fastapi import FastAPI, HTTPException, Request

# Streaming engine will be the default soon.
pl.Config.set_engine_affinity("streaming")

# ClickBench timings must include serializing the full query result back
# to the client (README, "Output Suppression"), so render tables without
# any row/column/cell truncation — nothing may be suppressed.
pl.Config.set_tbl_rows(-1)
pl.Config.set_tbl_cols(-1)
pl.Config.set_tbl_width_chars(-1)
pl.Config.set_fmt_str_lengths(65535)

app = FastAPI()
hits: pl.LazyFrame | None = None
parquet_glob: str = "hits_*.parquet"


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/load")
def load():
    global hits
    start = timeit.default_timer()
    # Lazy: just builds the plan. Data is read on each query collect().
    # The partitioned files store strings as BYTE_ARRAY without a UTF8
    # annotation, so they are read as Binary; cast them back to String.
    hits = pl.scan_parquet(parquet_glob).with_columns(
        pl.col(pl.Binary).cast(pl.String, strict=False),
        (pl.col("EventTime") * int(1e6)).cast(pl.Datetime(time_unit="us")),
        pl.col("EventDate").cast(pl.Date),
    )
    elapsed = round(timeit.default_timer() - start, 3)
    return {"elapsed": elapsed}


# Build the lazy scan at startup. Nothing is read here, so this is
# equivalent to another engine registering a view over the Parquet data
# before its timer starts. With the plan built at startup, the entry can
# run as BENCH_DURABLE=yes: a restarted server can answer queries
# straight away, and the driver doesn't add ./load's wall time (curl,
# python3, sync) to each cold run.
load()


@app.post("/query")
async def query(request: Request):
    if hits is None:
        raise HTTPException(status_code=409, detail="DataFrame not loaded; POST /load first")
    code = (await request.body()).decode("utf-8").strip()
    if not code:
        raise HTTPException(status_code=400, detail="empty query")
    try:
        compiled = compile(code, "<query>", "eval")
    except SyntaxError as e:
        raise HTTPException(status_code=400, detail=f"syntax error: {e}")
    start = timeit.default_timer()
    value = eval(compiled, {"hits": hits, "pl": pl, "date": date})
    # Rendering the result is part of the timed run: ClickBench measures
    # back-to-back runtimes including returning the result to the client
    # (issue #1397). polars DataFrames / Series / LazyFrames have a useful
    # __str__; everything else (scalar, tuple, dict, ...) falls through
    # repr.
    if isinstance(value, (pl.DataFrame, pl.Series, pl.LazyFrame)):
        result = str(value)
    else:
        result = repr(value)
    elapsed = round(timeit.default_timer() - start, 3)
    return {"elapsed": elapsed, "result": result}


@app.get("/data-size")
def data_size():
    # LazyFrame doesn't materialize; report total on-disk parquet size.
    total = 0
    for path in glob.glob(parquet_glob):
        try:
            total += os.path.getsize(path)
        except OSError:
            pass
    return {"bytes": total}


if __name__ == "__main__":
    port = int(os.environ.get("BENCH_POLARS_PORT", "8000"))
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
