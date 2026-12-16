#!/usr/bin/env python3
"""Python stdlib ThreadingHTTPServer wrapper for ClickBench TQEX runs.

Conforms strictly to ClickHouse/ClickBench/lib/benchmark-common.sh and
ClickBench/random/ participation contracts:
- Zero third-party web server dependencies (stdlib http.server only).
- Zero custom TQEX_* capacity tuning env vars (true "tuned": "no").
- Two-state GET /health readiness: returns HTTP 200 immediately for :memory:
  or before hits.db exists as a non-empty regular file; when a non-empty
  durable DB file exists on disk, eagerly opens DuckDB read-only catalog,
  loads the extension, and runs SELECT 1 once (zero table scan) before
  returning 200 (or HTTP 503 with JSON error on open/load failure).
- Thread-safe reusable DuckDB cursor pool supporting concurrent POST /query
  workers (e.g. RANDOM_PARALLEL_QUERIES=4) while reusing a hot primary session
  for sequential runs with zero extra overhead.
- Executes arbitrary SQL (zero query-ID lookup) and times full execution
  including fetching and formatting/serializing all returned rows.
"""

from __future__ import annotations

import ctypes
import datetime
import decimal
import json
import math
import os
import pathlib
import queue
import re
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


def _bootstrap_tqex_import() -> None:
    here = pathlib.Path(__file__).resolve()
    candidates: list[pathlib.Path] = []
    configured_root = os.environ.get("TENZZA_PROJECT_ROOT") or os.environ.get("TQEX_PROJECT_ROOT")
    if configured_root:
        candidates.append(pathlib.Path(configured_root).expanduser())
    if len(here.parents) >= 3:
        candidates.append(here.parents[2])
    candidates.append(here.parent / "tenzzadb_repo")
    candidates.append(here.parent / "tqex_repo")
    for root in candidates:
        if (root / "tqex" / "__init__.py").is_file():
            root_str = str(root)
            if root_str not in sys.path:
                sys.path.insert(0, root_str)
            break


_bootstrap_tqex_import()
import tqex  # noqa: E402


MEMORY_LIMIT_RE = re.compile(r"^[1-9]\d*(?:KB|MB|GB|TB)$")


def detect_cuda_available() -> bool:
    """Detect whether at least one CUDA or AMD ROCm HIP GPU is available without importing PyTorch."""
    for lib_name in ("libcuda.so.1", "libcuda.so"):
        try:
            lib = ctypes.CDLL(lib_name)
        except OSError:
            continue
        try:
            if lib.cuInit(0) == 0:
                count = ctypes.c_int(0)
                if lib.cuDeviceGetCount(ctypes.byref(count)) == 0 and count.value > 0:
                    return True
        except Exception:
            pass
        break
    for lib_name in ("libamdhip64.so.7", "libamdhip64.so.6", "libamdhip64.so"):
        try:
            lib = ctypes.CDLL(lib_name)
        except OSError:
            continue
        try:
            count = ctypes.c_int(0)
            if lib.hipGetDeviceCount(ctypes.byref(count)) == 0 and count.value > 0:
                return True
        except Exception:
            pass
        break
    return False


def compute_default_memory_limit() -> str:
    """Return integer ~75% of host physical RAM (min 6GB) formatted as '<N>GB'."""
    override = os.environ.get("BENCH_TQEX_MEMORY_LIMIT", "").strip().upper()
    if override and MEMORY_LIMIT_RE.fullmatch(override):
        return override

    host_bytes = 0
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    host_bytes = int(line.split()[1]) * 1024
                    break
    except (OSError, ValueError):
        host_bytes = 0

    if host_bytes <= 0:
        try:
            page_size = os.sysconf("SC_PAGE_SIZE")
            phys_pages = os.sysconf("SC_PHYS_PAGES")
            if page_size > 0 and phys_pages > 0:
                host_bytes = page_size * phys_pages
        except (AttributeError, OSError, ValueError):
            host_bytes = 0

    gb = max(6, int(host_bytes * 0.75 // (1024**3))) if host_bytes > 0 else 6
    return f"{gb}GB"


_WARMED_FAST_GPU_LIBS: dict[str, ctypes.CDLL] = {}


def _find_fast_gpu_library() -> pathlib.Path | None:
    """Resolve libtqex_rocm_fast.so using the same search order as the DuckDB extension."""
    candidates: list[pathlib.Path] = []
    override = os.environ.get("TQEX_LIBTORCH_LIBRARY", "").strip()
    if override:
        ov_path = pathlib.Path(override).expanduser()
        if ov_path.name == "libtqex_libtorch.so":
            candidates.append(ov_path.with_name("libtqex_rocm_fast.so"))
        elif ov_path.name == "libtqex_rocm_fast.so":
            candidates.append(ov_path)

    ext_env = os.environ.get("TQEX_DUCKDB_EXTENSION", "").strip()
    if ext_env:
        ext_dir = pathlib.Path(ext_env).expanduser().resolve().parent
        candidates.append(ext_dir / "libtqex_rocm_fast.so")
        if len(ext_dir.parents) >= 5:
            candidates.append(ext_dir.parents[4] / "native" / "build" / "libtqex_rocm_fast.so")
        if len(ext_dir.parents) >= 3:
            candidates.append(ext_dir.parents[2] / "native" / "build" / "libtqex_rocm_fast.so")

    here = pathlib.Path(__file__).resolve()
    roots: list[pathlib.Path] = []
    configured_root = (
        os.environ.get("TENZZA_PROJECT_ROOT", "").strip()
        or os.environ.get("TQEX_PROJECT_ROOT", "").strip()
    )
    if configured_root:
        roots.append(pathlib.Path(configured_root).expanduser())
    if len(here.parents) >= 3:
        roots.append(here.parents[2])
    roots.append(here.parent / "tenzzadb_repo")
    roots.append(here.parent / "tqex_repo")
    roots.append(pathlib.Path.cwd())
    for root in roots:
        candidates.append(root / "native" / "build" / "libtqex_rocm_fast.so")

    for cand in candidates:
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if resolved.is_file():
            return resolved
    return None


def _warm_fast_gpu_runtime(device: str) -> ctypes.CDLL | None:
    """Pre-warm CUDA/HIP runtime and libtqex_rocm_fast.so pinned ring pool without opening any DB.

    Never loads libtqex_libtorch.so (keeps runtime_mode == FAST_ONLY).
    """
    dev_idx: int | None = None
    if device.startswith("cuda:"):
        try:
            dev_idx = int(device.split(":", 1)[1])
        except ValueError:
            return None
    elif device == "auto":
        if detect_cuda_available():
            dev_idx = 0
    if dev_idx is None or dev_idx < 0:
        return None

    lib_path = _find_fast_gpu_library()
    if lib_path is None:
        return None
    key = str(lib_path)
    try:
        lib = _WARMED_FAST_GPU_LIBS.get(key)
        if lib is None:
            lib = ctypes.CDLL(key)
            _WARMED_FAST_GPU_LIBS[key] = lib
        probe = getattr(lib, "tqex_rocm_fast_device_available", None)
        if probe is not None:
            probe.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_size_t]
            probe.restype = ctypes.c_int
            err_buf = ctypes.create_string_buffer(256)
            probe(dev_idx, err_buf, len(err_buf))
        get_store = getattr(lib, "tqex_gpu_column_store_v1", None)
        if get_store is not None:
            get_store.argtypes = []
            get_store.restype = ctypes.c_void_p
            get_store()
        warmup_rt = getattr(lib, "tqex_gpu_store_warmup_runtime_v1", None)
        if warmup_rt is not None:
            warmup_rt.argtypes = []
            warmup_rt.restype = ctypes.c_int
            warmup_rt()
        return lib
    except Exception:
        return None


def detect_runtime_mode() -> str:
    """Inspect /proc/self/maps to report whether libtqex_libtorch.so was loaded."""
    try:
        maps = pathlib.Path("/proc/self/maps").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return "FAST_ONLY"
    return "LIBTORCH" if "libtqex_libtorch.so" in maps else "FAST_ONLY"


def _escape_tsv_text(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("\t", "\\t")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


def format_tsv_cell(value: Any) -> str:
    """Format one result cell for TSV output compatible with ClickBench validate.py."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        return repr(value)
    if isinstance(value, decimal.Decimal):
        return str(value)
    if isinstance(value, datetime.datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return _escape_tsv_text(bytes(value).decode("utf-8", errors="replace"))
    return _escape_tsv_text(str(value))


def format_rows_tsv(rows: list[tuple[Any, ...]]) -> str:
    """Serialize all rows untruncated as tab-separated lines."""
    if not rows:
        return ""
    return "\n".join("\t".join(format_tsv_cell(cell) for cell in row) for row in rows)


def serialize_json_cell(value: Any) -> Any:
    """Convert one result cell into a JSON-serializable value preserving exact types."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return str(value)
        return value
    if isinstance(value, decimal.Decimal):
        return float(value) if not value.is_nan() else "NaN"
    if isinstance(value, datetime.datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8", errors="replace")
    return str(value)


class TqexServerState:
    """Manages lazy read-only TQEX DB open and a thread-safe reusable cursor pool."""

    def __init__(
        self,
        *,
        db_path: str | os.PathLike[str],
        device: str | None = None,
        mode: str = "auto",
        require_native: bool = False,
        memory_limit: str | None = None,
        temp_directory: str | os.PathLike[str] | None = None,
        trace_status: bool = False,
    ) -> None:
        raw_db_path = os.fspath(db_path)
        self._is_memory = raw_db_path == ":memory:"
        self.db_path: str | pathlib.Path = ":memory:" if self._is_memory else pathlib.Path(raw_db_path)
        self._explicit_device = bool(device)
        self.device = device.strip().lower() if device else ("cuda:0" if detect_cuda_available() else "cpu")
        self.mode = mode.strip().lower()
        self.require_native = bool(require_native)
        self.memory_limit = memory_limit or compute_default_memory_limit()
        if temp_directory is not None:
            self.temp_directory: pathlib.Path | None = pathlib.Path(temp_directory)
        elif self._is_memory:
            self.temp_directory = None
        else:
            assert isinstance(self.db_path, pathlib.Path)
            self.temp_directory = self.db_path.resolve().parent / ".tqex-tmp"
        self.trace_status = bool(trace_status)

        self._init_lock = threading.Lock()
        self._cursor_create_lock = threading.Lock()
        self._conn: tqex.TqexConnection | None = None
        self._primary_cursor: Any = None
        self._cursor_pool: queue.LifoQueue[Any] = queue.LifoQueue()
        self._extra_cursors: set[Any] = set()
        self._closed = False
        self._fast_gpu_lib: ctypes.CDLL | None = None
        if self.mode != "duckdb" and self.device != "cpu":
            self._fast_gpu_lib = _warm_fast_gpu_runtime(self.device)

    def _configure_cursor(self, cursor: Any) -> None:
        cursor.execute(f"SET tqex_execution_mode='{self.mode}'")
        cursor.execute(f"SET tqex_device='{self.device}'")
        cursor.execute(f"SET tqex_required={'true' if self.require_native else 'false'}")
        cursor.execute("SET tqex_expression_fusion='auto'")

    def _has_nonempty_db_file(self) -> bool:
        if self._is_memory or not isinstance(self.db_path, pathlib.Path):
            return False
        try:
            return self.db_path.is_file() and self.db_path.stat().st_size > 0
        except OSError:
            return False

    def _open_with_device(self, chosen_device: str, *, read_only: bool) -> tqex.TqexConnection:
        conn = tqex.connect(
            self.db_path,
            mode=self.mode,
            device=chosen_device,
            read_only=read_only,
            require_native=self.require_native,
            cpu_threads=8,
            memory_limit=self.memory_limit,
            temp_directory=self.temp_directory,
        )
        try:
            conn._connection.execute("SELECT 1").fetchall()
            if self.mode != "duckdb" and chosen_device != "cpu":
                try:
                    conn._connection.execute("SELECT tqex_warmup_runtime()").fetchall()
                except Exception:
                    pass
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            raise
        return conn

    def _ensure_open(self) -> None:
        if self._conn is not None:
            return
        with self._init_lock:
            if self._conn is not None:
                return
            if self._closed:
                raise RuntimeError("TQEX server is shutting down")
            if not self._is_memory:
                assert isinstance(self.db_path, pathlib.Path)
                if not self.db_path.is_file():
                    raise FileNotFoundError(f"database not found: {self.db_path}")

            read_only = not self._is_memory
            chosen_device = self.device
            try:
                conn = self._open_with_device(chosen_device, read_only=read_only)
            except Exception:
                if self._explicit_device or chosen_device == "cpu":
                    raise
                chosen_device = "cpu"
                conn = self._open_with_device(chosen_device, read_only=read_only)

            self.device = chosen_device
            self._primary_cursor = conn._connection
            self._cursor_pool.put(self._primary_cursor)
            self._conn = conn

    def ensure_ready_for_health(self) -> None:
        """Enforce two-state /health readiness (State A: no-op; State B: eager open + SELECT 1)."""
        if self._conn is not None:
            return
        if not self._has_nonempty_db_file():
            return
        self._ensure_open()

    def _acquire_cursor(self) -> Any:
        self._ensure_open()
        try:
            return self._cursor_pool.get_nowait()
        except queue.Empty:
            pass
        with self._cursor_create_lock:
            assert self._conn is not None
            cur = self._conn.cursor()
            self._configure_cursor(cur)
            self._extra_cursors.add(cur)
            return cur

    def _release_cursor(self, cursor: Any, *, healthy: bool) -> None:
        if self._closed:
            if cursor is not self._primary_cursor:
                try:
                    cursor.close()
                except Exception:
                    pass
                with self._cursor_create_lock:
                    self._extra_cursors.discard(cursor)
            return
        if healthy or cursor is self._primary_cursor:
            self._cursor_pool.put(cursor)
            return
        with self._cursor_create_lock:
            self._extra_cursors.discard(cursor)
        try:
            cursor.close()
        except Exception:
            pass

    def load(self) -> dict[str, Any]:
        """Lazily open hits.db read-only and warm runtime without touching hits data."""
        t0 = time.perf_counter()
        cur = self._acquire_cursor()
        healthy = True
        try:
            cur.execute("SELECT 1").fetchall()
        except Exception:
            healthy = False
            raise
        finally:
            self._release_cursor(cur, healthy=healthy)
        elapsed = time.perf_counter() - t0
        return {"status": "ok", "elapsed": elapsed}

    def query(self, sql: str, *, include_json_rows: bool = True) -> dict[str, Any]:
        """Execute arbitrary SQL and return untruncated TSV output, rows, columns, and elapsed."""
        cur = self._acquire_cursor()
        healthy = True
        try:
            t0 = time.perf_counter()
            rel = cur.execute(sql)
            description = cur.description or ()
            raw_rows = rel.fetchall() if description else []
            output = format_rows_tsv(raw_rows)
            elapsed = time.perf_counter() - t0

            payload: dict[str, Any] = {
                "elapsed": elapsed,
                "output": output,
            }
            if include_json_rows:
                payload["columns"] = [str(item[0]) for item in description]
                payload["rows"] = [[serialize_json_cell(cell) for cell in row] for row in raw_rows]
            if self.trace_status:
                srow = cur.execute("SELECT * FROM tqex_hook_status()").fetchone()
                scols = [str(item[0]) for item in (cur.description or ())]
                status_map = dict(zip(scols, srow)) if srow is not None else {}
                payload["status"] = {k: serialize_json_cell(v) for k, v in status_map.items()}
                payload["runtime_mode"] = detect_runtime_mode()
            return payload
        except Exception:
            healthy = False
            raise
        finally:
            self._release_cursor(cur, healthy=healthy)

    def _companion_tzdb_bytes(self) -> int:
        if self._is_memory or not isinstance(self.db_path, pathlib.Path):
            return 0
        parent = self.db_path.parent if str(self.db_path.parent) else pathlib.Path(".")
        if not parent.is_dir():
            return 0
        stem = self.db_path.stem
        candidates = [
            parent / f"{stem}.tzdb",
            pathlib.Path(f"{self.db_path}.tzdb"),
        ]
        prefix = f"{stem}."
        try:
            for entry in parent.iterdir():
                if entry.name.startswith(prefix) and entry.name.endswith(".tzdb"):
                    candidates.append(entry)
        except OSError:
            pass
        seen: set[tuple[int, int]] = set()
        total = 0
        for cand in candidates:
            try:
                if not cand.is_file():
                    continue
                st = cand.stat()
            except OSError:
                continue
            key = (st.st_dev, st.st_ino)
            if key in seen:
                continue
            seen.add(key)
            total += int(st.st_size)
        return total

    def data_size(self) -> int:
        if self._is_memory or not isinstance(self.db_path, pathlib.Path):
            return 0
        try:
            db_bytes = int(self.db_path.stat().st_size)
        except OSError:
            db_bytes = 0
        return db_bytes + self._companion_tzdb_bytes()

    def status_summary(self) -> dict[str, Any]:
        return {
            "db_path": str(self.db_path),
            "db_open": self._conn is not None,
            "device": self.device,
            "mode": self.mode,
            "require_native": self.require_native,
            "memory_limit": self.memory_limit,
            "runtime_mode": detect_runtime_mode(),
        }

    def close(self) -> None:
        with self._init_lock:
            self._closed = True
            with self._cursor_create_lock:
                extra = list(self._extra_cursors)
                self._extra_cursors.clear()
            for cur in extra:
                try:
                    cur.close()
                except Exception:
                    pass
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None
                self._primary_cursor = None


class ClickBenchHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address: tuple[str, int], state: TqexServerState) -> None:
        self.state = state
        super().__init__(server_address, ClickBenchRequestHandler)


class ClickBenchRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    _log_http = os.environ.get("BENCH_TQEX_HTTP_LOG", "0").strip() == "1"

    def log_message(self, format: str, *args: Any) -> None:
        if self._log_http:
            super().log_message(format, *args)

    def _send_json(self, code: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _send_tsv(self, code: int, text: str, elapsed: float) -> None:
        if text and not text.endswith("\n"):
            text += "\n"
        body = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/tab-separated-values; charset=utf-8")
        self.send_header("X-TQEX-Elapsed", f"{elapsed:.6f}")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> bytes:
        length_header = self.headers.get("Content-Length")
        if length_header is not None:
            length = int(length_header)
            return self.rfile.read(length) if length > 0 else b""
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            chunks: list[bytes] = []
            while True:
                line = self.rfile.readline()
                if not line:
                    break
                size = int(line.split(b";", 1)[0].strip(), 16)
                if size == 0:
                    self.rfile.readline()
                    break
                chunks.append(self.rfile.read(size))
                self.rfile.read(2)
            return b"".join(chunks)
        return b""

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        state: TqexServerState = self.server.state  # type: ignore[attr-defined]
        if path == "/health":
            try:
                state.ensure_ready_for_health()
            except Exception as exc:
                self._send_json(503, {"error": f"health check failed: {exc}"})
                return
            self._send_json(200, {"status": "ok"})
            return
        if path == "/data-size":
            self._send_json(200, {"bytes": state.data_size()})
            return
        if path == "/status":
            self._send_json(200, state.status_summary())
            return
        self._send_json(404, {"error": f"unknown endpoint: {path}"})

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        state: TqexServerState = self.server.state  # type: ignore[attr-defined]
        if path == "/load":
            try:
                _ = self._read_body()
                result = state.load()
                self._send_json(200, result)
            except Exception as exc:
                self._send_json(500, {"error": f"load failed: {exc}"})
            return

        if path == "/query":
            try:
                raw_body = self._read_body()
                sql = raw_body.decode("utf-8", errors="replace").strip()
                if not sql:
                    self._send_json(400, {"error": "empty SQL query"})
                    return
                accept = self.headers.get("Accept", "")
                want_tsv = "text/tab-separated-values" in accept and not state.trace_status
                result = state.query(sql, include_json_rows=not want_tsv)
                if want_tsv:
                    self._send_tsv(200, result["output"], float(result["elapsed"]))
                else:
                    self._send_json(200, result)
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})
            return

        self._send_json(404, {"error": f"unknown endpoint: {path}"})


def create_server() -> ClickBenchHTTPServer:
    host = os.environ.get("BENCH_TQEX_HOST", "127.0.0.1")
    port = int(os.environ.get("BENCH_TQEX_PORT", "8000"))
    db_path = os.environ.get("BENCH_TQEX_DB", "hits.db")
    device = os.environ.get("BENCH_TQEX_DEVICE") or None
    mode = os.environ.get("BENCH_TQEX_MODE", "auto")
    require_native = os.environ.get("TQEX_CLICKBENCH_REQUIRE_NATIVE", "0").strip() == "1"
    trace_status = os.environ.get("TQEX_CLICKBENCH_TRACE_STATUS", "0").strip() == "1"
    temp_dir = os.environ.get("BENCH_TQEX_TEMP_DIR") or None

    state = TqexServerState(
        db_path=db_path,
        device=device,
        mode=mode,
        require_native=require_native,
        temp_directory=temp_dir,
        trace_status=trace_status,
    )
    return ClickBenchHTTPServer((host, port), state)


def main() -> int:
    server = create_server()

    def _handle_signal(_signum: int, _frame: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    try:
        server.serve_forever(poll_interval=0.1)
    finally:
        server.server_close()
        server.state.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
