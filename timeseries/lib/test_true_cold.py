import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest import mock

from lib.compare import cold_latency, warm_latency
from lib.query_runner import (
    log_query_completion,
    merge_fragments,
    run_repetitions,
    select_queries,
)


class QuerySelectionTest(unittest.TestCase):
    def test_selection_preserves_suite_order(self):
        queries = [{"name": "q1"}, {"name": "q2"}, {"name": "q3"}]
        selected = select_queries(queries, ["q3", "q1"])
        self.assertEqual(["q1", "q3"], [query["name"] for query in selected])

    def test_selection_rejects_unknown_name(self):
        with self.assertRaisesRegex(ValueError, "unknown query"):
            select_queries([{"name": "q1"}], ["missing"])


class FragmentMergeTest(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)

    def write_json(self, name, value):
        path = os.path.join(self.tempdir.name, name)
        with open(path, "w") as f:
            json.dump(value, f)
        return path

    def test_merges_fragments_and_lifecycle_in_order(self):
        names = [f"q{i:02d}" for i in range(1, 41)]
        fragments = []
        for name in names:
            fragments.append(
                self.write_json(
                    name + ".json",
                    {
                        "backend": "test",
                        "runs": 3,
                        "queries": [{"name": name, "latencies": [1, 2, 3]}],
                    },
                )
            )
        lifecycle = self.write_json(
            "lifecycle.json",
            [
                {
                    "query": name,
                    "topology_stop_success": True,
                    "restart_success": True,
                    "cache_drop_success": True,
                    "stopped_cache_drop_success": True,
                    "post_restart_cache_drop_success": True,
                }
                for name in names
            ],
        )

        result = merge_fragments(fragments, lifecycle, names)

        self.assertEqual(names, [query["name"] for query in result["queries"]])
        self.assertEqual("true-cold", result["query_posture"]["name"])
        self.assertEqual(40, result["query_posture"]["completed_queries"])

    def test_rejects_out_of_order_lifecycle(self):
        names = [f"q{i:02d}" for i in range(1, 41)]
        fragments = [
            self.write_json(
                name + ".json",
                {
                    "runs": 3,
                    "queries": [{"name": name, "latencies": [1.0, 2.0, 3.0]}],
                },
            )
            for name in names
        ]
        lifecycle = self.write_json(
            "lifecycle.json",
            [
                {
                    "query": name,
                    "topology_stop_success": True,
                    "restart_success": True,
                    "cache_drop_success": True,
                    "stopped_cache_drop_success": True,
                    "post_restart_cache_drop_success": True,
                }
                for name in reversed(names)
            ],
        )

        with self.assertRaisesRegex(ValueError, "lifecycle order"):
            merge_fragments(fragments, lifecycle, names)

    def test_accepts_explicit_cold_query_error(self):
        names = [f"q{i:02d}" for i in range(1, 41)]
        fragments = [
            self.write_json(
                name + ".json",
                {
                    "runs": 3,
                    "queries": [
                        {
                            "name": name,
                            "latencies": [None, 2.0, 3.0]
                            if name == names[0]
                            else [1.0, 2.0, 3.0],
                            "error": "cold query failed" if name == names[0] else None,
                            "run_errors": [{"run": 1, "error": "cold query failed"}]
                            if name == names[0]
                            else [],
                        }
                    ],
                },
            )
            for name in names
        ]
        lifecycle = self.write_json(
            "lifecycle.json",
            [
                {
                    "query": name,
                    "topology_stop_success": True,
                    "restart_success": True,
                    "cache_drop_success": True,
                    "stopped_cache_drop_success": True,
                    "post_restart_cache_drop_success": True,
                }
                for name in names
            ],
        )

        result = merge_fragments(fragments, lifecycle, names)

        self.assertIsNone(result["queries"][0]["latencies"][0])
        self.assertEqual(1, result["queries"][0]["run_errors"][0]["run"])

    def test_rejects_missing_latency_without_explicit_error(self):
        names = [f"q{i:02d}" for i in range(1, 41)]
        fragments = [
            self.write_json(
                name + ".json",
                {
                    "runs": 3,
                    "queries": [
                        {
                            "name": name,
                            "latencies": [None, 2.0, 3.0]
                            if name == names[0]
                            else [1.0, 2.0, 3.0],
                            "run_errors": [],
                        }
                    ],
                },
            )
            for name in names
        ]
        lifecycle = self.write_json(
            "lifecycle.json",
            [
                {
                    "query": name,
                    "topology_stop_success": True,
                    "restart_success": True,
                    "cache_drop_success": True,
                    "stopped_cache_drop_success": True,
                    "post_restart_cache_drop_success": True,
                }
                for name in names
            ],
        )

        with self.assertRaisesRegex(ValueError, "lacks a result or explicit error"):
            merge_fragments(fragments, lifecycle, names)

    def test_subset_merge_does_not_label_full_posture(self):
        names = ["q01", "q02"]
        fragments = [
            self.write_json(
                name + ".json",
                {
                    "runs": 3,
                    "queries": [{"name": name, "latencies": [1.0, 2.0, 3.0]}],
                },
            )
            for name in names
        ]
        lifecycle = self.write_json(
            "lifecycle.json",
            [
                {
                    "query": name,
                    "topology_stop_success": True,
                    "restart_success": True,
                    "cache_drop_success": True,
                    "stopped_cache_drop_success": True,
                    "post_restart_cache_drop_success": True,
                }
                for name in names
            ],
        )

        result = merge_fragments(fragments, lifecycle, names, subset=True)

        self.assertNotIn("query_posture", result)
        self.assertEqual(
            "true-cold-subset", result["query_fragment_posture"]["name"]
        )

    def test_full_merge_still_requires_forty_queries(self):
        lifecycle = self.write_json("lifecycle.json", [])
        with self.assertRaisesRegex(ValueError, "requires 40 queries"):
            merge_fragments([], lifecycle, ["q01"])

    def test_merges_query_phase_hook_provenance(self):
        names = [f"q{i:02d}" for i in range(1, 41)]
        fragments = [
            self.write_json(
                name + ".json",
                {
                    "runs": 3,
                    "queries": [{"name": name, "latencies": [1.0, 2.0, 3.0]}],
                },
            )
            for name in names
        ]
        lifecycle = self.write_json(
            "lifecycle.json",
            [
                {
                    "query": name,
                    "topology_stop_success": True,
                    "restart_success": True,
                    "cache_drop_success": True,
                    "stopped_cache_drop_success": True,
                    "post_restart_cache_drop_success": True,
                }
                for name in names
            ],
        )
        hooks = {
            "begin": {
                "env": "BENCH_QUERY_PHASE_BEGIN_HOOK",
                "path": "/tmp/begin-hook",
                "ran": True,
                "exit_code": 0,
                "query_index": 1,
                "query": names[0],
            },
            "end": {
                "env": "BENCH_QUERY_PHASE_END_HOOK",
                "path": "/tmp/end-hook",
                "ran": True,
                "exit_code": 0,
                "query_index": 40,
                "query": names[-1],
            },
        }

        result = merge_fragments(fragments, lifecycle, names, instrumentation=hooks)

        self.assertEqual(hooks, result["query_posture"]["query_phase_hooks"])
        self.assertNotIn("ebs", json.dumps(result["query_posture"]).lower())


class FakeResponse:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self.body = body or {"status": "success", "data": {"resultType": "vector", "result": []}}
        self.text = json.dumps(self.body)

    def json(self):
        return self.body


class RunRepetitionsTest(unittest.TestCase):
    def run_with(self, *responses):
        runs = [(float(i), response) for i, response in enumerate(responses, 1)]
        with mock.patch("lib.query_runner.run_once", side_effect=runs):
            return run_repetitions("http://example", {"name": "q"}, {}, 3, reject_partial=True)

    def test_three_good_runs(self):
        latencies, _data, fingerprint, error, run_errors = self.run_with(
            FakeResponse(), FakeResponse(), FakeResponse()
        )
        self.assertEqual([1.0, 2.0, 3.0], latencies)
        self.assertEqual("vector", fingerprint["result_type"])
        self.assertIsNone(error)
        self.assertEqual([], run_errors)

    def test_failed_warm_run_is_an_error_and_has_no_latency(self):
        partial = {"status": "success", "isPartial": True, "data": {"resultType": "vector", "result": []}}
        for bad in (
            FakeResponse(422, {"status": "error"}),
            FakeResponse(200, {"status": "error"}),
            FakeResponse(200, partial),
        ):
            latencies, _data, fingerprint, error, run_errors = self.run_with(
                FakeResponse(), FakeResponse(), bad
            )
            self.assertEqual([1.0, 2.0, None], latencies)
            self.assertIsNotNone(fingerprint)
            self.assertIsNotNone(error)
            self.assertEqual([3], [item["run"] for item in run_errors])

    def test_failed_run_keeps_null_latency_slot(self):
        with mock.patch(
            "lib.query_runner.run_once",
            side_effect=[RuntimeError("cold failed"), (2.0, FakeResponse()), (3.0, FakeResponse())],
        ):
            latencies, _data, _fingerprint, error, run_errors = run_repetitions(
                "http://example", {"name": "q"}, {}, 3
            )

        self.assertEqual([None, 2.0, 3.0], latencies)
        self.assertEqual("cold failed", error)
        self.assertEqual([{"run": 1, "error": "cold failed"}], run_errors)
        self.assertIsNone(cold_latency({"latencies": latencies}))
        self.assertEqual(2.0, warm_latency({"latencies": latencies}))


class QueryCompletionLogTest(unittest.TestCase):
    def test_logs_timestamped_success(self):
        output = io.StringIO()
        with redirect_stderr(output):
            log_query_completion("test", 2, 40, "q02", None, now=0)

        self.assertEqual(
            "[1970-01-01T00:00:00Z] [test] query complete "
            "index=2/40 name=q02 status=ok\n",
            output.getvalue(),
        )

    def test_logs_timestamped_error(self):
        output = io.StringIO()
        with redirect_stderr(output):
            log_query_completion("test", 1, 1, "q01", "failed", now=0)

        self.assertIn("name=q01 status=error", output.getvalue())


class CacheDropTest(unittest.TestCase):
    def test_settle_log_has_timestamp_and_progress(self):
        common = os.path.join(os.path.dirname(__file__), "bench_common.sh")
        script = f"""
source {common!r}
bench_timestamp_utc() {{ echo 2026-08-26T12:34:56Z; }}
bench_log_settle test 50% "stage=merge active=2"
bench_log_settle_stage test 75% "stage=optimize"
"""
        completed = subprocess.run(
            ["bash", "-c", script], check=False, capture_output=True, text=True
        )
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertEqual(
            "[2026-08-26T12:34:56Z] [test] settle progress=50% "
            "stage=merge active=2\n"
            "[2026-08-26T12:34:56Z] [test] settle progress=unknown "
            "stage_progress=75% stage=optimize\n",
            completed.stderr,
        )

    def test_settle_progress_helpers(self):
        common = os.path.join(os.path.dirname(__file__), "bench_common.sh")
        script = f"""
source {common!r}
bench_progress_between 100 150 200
bench_progress_remaining 200 50
bench_progress_remaining 0 0
"""
        completed = subprocess.run(
            ["bash", "-c", script], check=False, capture_output=True, text=True
        )
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertEqual(["50%", "75%", "unknown"], completed.stdout.splitlines())

    def test_cache_drop_failure_is_returned(self):
        common = os.path.join(os.path.dirname(__file__), "bench_common.sh")
        script = f"""
source {common!r}
sudo() {{ return 17; }}
if bench_drop_caches; then
  exit 1
fi
"""
        completed = subprocess.run(
            ["bash", "-c", script], check=False, capture_output=True, text=True
        )
        self.assertEqual(0, completed.returncode)

    def test_lifecycle_records_both_cache_drops(self):
        common = os.path.join(os.path.dirname(__file__), "bench_common.sh")
        with tempfile.TemporaryDirectory() as tempdir:
            lifecycle = os.path.join(tempdir, "lifecycle.json")
            script = f"""
source {common!r}
bench_append_query_lifecycle {lifecycle!r} q1 1 12 \
  '{{"cached_kb": 10}}' '{{"cached_kb": 1}}' \
  '{{"cached_kb": 4}}' '{{"cached_kb": 0}}' 0
"""
            completed = subprocess.run(
                ["bash", "-c", script], check=False, capture_output=True, text=True
            )
            self.assertEqual(0, completed.returncode, completed.stderr)
            with open(lifecycle) as f:
                record = json.load(f)[0]

        self.assertTrue(record["stopped_cache_drop_success"])
        self.assertTrue(record["post_restart_cache_drop_success"])
        self.assertEqual(0, record["post_restart_cache_after"]["cached_kb"])
        self.assertEqual(0, record["processes_dead_before_stop"])

    def test_lifecycle_records_processes_that_died_before_stop(self):
        common = os.path.join(os.path.dirname(__file__), "bench_common.sh")
        with tempfile.TemporaryDirectory() as tempdir:
            lifecycle = os.path.join(tempdir, "lifecycle.json")
            script = f"""
source {common!r}
bench_append_query_lifecycle {lifecycle!r} q1 1 12 \
  '{{"cached_kb": 10}}' '{{"cached_kb": 1}}' \
  '{{"cached_kb": 4}}' '{{"cached_kb": 0}}' 2
"""
            completed = subprocess.run(
                ["bash", "-c", script], check=False, capture_output=True, text=True
            )
            self.assertEqual(0, completed.returncode, completed.stderr)
            with open(lifecycle) as f:
                record = json.load(f)[0]

        self.assertEqual(2, record["processes_dead_before_stop"])
        self.assertTrue(record["topology_stop_success"])

    def test_stop_counts_an_already_exited_process_and_succeeds(self):
        # A server OOM-killed while serving a query is already stopped; the run
        # must continue so the remaining queries are still measured.
        common = os.path.join(os.path.dirname(__file__), "bench_common.sh")
        script = f"""
source {common!r}
BENCH_TOPOLOGY_DIED=0
stop_topology() {{
  bench_note_topology_death server
  return 0
}}
bench_require_topology_action stop stop_topology q1 || exit 1
[[ "$BENCH_TOPOLOGY_DIED" == "1" ]] || exit 1
"""
        completed = subprocess.run(
            ["bash", "-c", script], check=False, capture_output=True, text=True
        )
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertIn("already exited", completed.stderr)

    def test_multi_process_restart_failure_is_returned(self):
        common = os.path.join(os.path.dirname(__file__), "bench_common.sh")
        script = f"""
source {common!r}
start_topology() {{
  local storage_started=1
  local query_started=0
  [[ "$storage_started" == "1" && "$query_started" == "1" ]]
}}
if bench_require_topology_action restart start_topology q1; then
  exit 1
fi
"""
        completed = subprocess.run(
            ["bash", "-c", script], check=False, capture_output=True, text=True
        )
        self.assertEqual(0, completed.returncode)


class ProcessStopTest(unittest.TestCase):
    def setUp(self):
        self.common = os.path.join(os.path.dirname(__file__), "bench_common.sh")

    def run_script(self, body):
        return subprocess.run(
            ["bash", "-c", f"source {self.common!r}\n{body}"],
            check=False,
            capture_output=True,
            text=True,
        )

    def test_process_exits_after_sigterm(self):
        completed = self.run_script(
            """
(trap 'exit 0' TERM; while :; do sleep 0.1; done) &
pid=$!
sleep 0.1
bench_stop_process "$pid" test-process 2
"""
        )
        self.assertEqual(0, completed.returncode, completed.stderr)

    def test_already_dead_process_is_counted(self):
        completed = self.run_script(
            """
(exit 0) &
pid=$!
wait "$pid"
BENCH_TOPOLOGY_DIED=0
bench_stop_process "$pid" test-process 2
[[ "$BENCH_TOPOLOGY_DIED" == "1" ]]
"""
        )
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertIn("already exited", completed.stderr)

    def test_timeout_kills_process_and_returns_failure(self):
        completed = self.run_script(
            """
(trap '' TERM; while :; do sleep 1; done) &
pid=$!
sleep 0.1
if bench_stop_process "$pid" test-process 0; then
  exit 1
fi
if kill -0 "$pid" 2>/dev/null; then
  exit 1
fi
"""
        )
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertIn("did not stop within 0s", completed.stderr)

    def test_rejects_invalid_timeout(self):
        completed = self.run_script(
            """
if bench_stop_process 999 test-process invalid; then
  exit 1
fi
"""
        )
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertIn("must be a non-negative integer", completed.stderr)


class QueryPhaseHookTest(unittest.TestCase):
    Q1 = "r01_select_pod_info"
    Q2 = "r02_select_container_mem_regex"

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.common = os.path.join(self.root, "lib", "bench_common.sh")
        self.events = os.path.join(self.tempdir.name, "events.log")
        self.work = os.path.join(self.tempdir.name, "work")
        self.out = os.path.join(self.tempdir.name, "out.json")
        self.manifest = os.path.join(self.tempdir.name, "manifest.json")
        os.mkdir(self.work)
        with open(self.manifest, "w") as f:
            json.dump(
                {"start_unix": 0, "num_steps": 2, "step_seconds": 15}, f
            )

    def write_hook(self, name, body, executable=True):
        path = os.path.join(self.tempdir.name, name)
        with open(path, "w") as f:
            f.write("#!/bin/sh\n")
            f.write(body)
        if executable:
            os.chmod(path, 0o755)
        else:
            os.chmod(path, 0o644)
        return path

    def coordinator_script(
        self,
        begin_hook="",
        end_hook="",
        fail_query="",
        fail_second_stop=False,
        extra="",
    ):
        fail_query_lit = fail_query or ""
        fail_stop = "1" if fail_second_stop else "0"
        return f"""
set -euo pipefail
source {self.common!r}
EVENT_LOG={self.events!r}
: > "$EVENT_LOG"
export EVENT_LOG
stop_fn() {{
  echo stop >> "$EVENT_LOG"
  if [[ {fail_stop!r} == 1 && "${{name:-}}" == {self.Q2!r} ]]; then
    return 1
  fi
}}
start_fn() {{ echo start >> "$EVENT_LOG"; }}
sync() {{ echo sync >> "$EVENT_LOG"; }}
bench_drop_caches() {{ echo drop >> "$EVENT_LOG"; }}
bench_cache_snapshot() {{ echo '{{"cached_kb":1}}'; }}
python3() {{
  local args=("$@") list=0 merge=0 out="" only="" progress_index="" progress_total="" i
  for ((i=0; i<${{#args[@]}}; i++)); do
    case "${{args[$i]}}" in
      --list-names) list=1 ;;
      --merge-fragment) merge=1 ;;
      --out) out="${{args[$((i+1))]}}" ;;
      --only) only="${{args[$((i+1))]}}" ;;
      --progress-index) progress_index="${{args[$((i+1))]}}" ;;
      --progress-total) progress_total="${{args[$((i+1))]}}" ;;
    esac
  done
  if [[ "$list" == 1 ]]; then
    /usr/bin/python3 "$@"
    return
  fi
  if [[ "$merge" == 1 ]]; then
    echo merge >> "$EVENT_LOG"
    /usr/bin/python3 "$@"
    return
  fi
  if [[ -n "$out" && -n "$only" ]]; then
    echo "query:$only:$progress_index/$progress_total" >> "$EVENT_LOG"
    if [[ "$only" == {fail_query_lit!r} && -n {fail_query_lit!r} ]]; then
      return 1
    fi
    /usr/bin/python3 - "$out" "$only" <<'PY'
import json, sys
path, name = sys.argv[1], sys.argv[2]
with open(path, "w") as f:
    json.dump({{"backend":"test","runs":3,"queries":[{{"name":name,"latencies":[1,2,3]}}]}}, f)
    f.write("\\n")
PY
    return
  fi
  /usr/bin/python3 "$@"
}}
export BENCH_QUERY_PHASE_BEGIN_HOOK={begin_hook!r}
export BENCH_QUERY_PHASE_END_HOOK={end_hook!r}
{extra}
bench_run_true_cold_queries stop_fn start_fn http://example test local \\
  {self.manifest!r} 0 {self.work!r} {self.out!r} \\
  '{self.Q1},{self.Q2}'
"""

    def run_script(self, script):
        return subprocess.run(
            ["bash", "-c", script],
            check=False,
            capture_output=True,
            text=True,
            cwd=self.root,
        )

    def event_lines(self):
        with open(self.events) as f:
            return [line.strip() for line in f if line.strip()]

    def test_non_executable_hook_fails_closed(self):
        begin = self.write_hook("begin.sh", "echo begin >> \"$EVENT_LOG\"\n", executable=False)
        completed = self.run_script(self.coordinator_script(begin_hook=begin))
        self.assertNotEqual(0, completed.returncode)
        self.assertIn("not an executable file", completed.stderr)
        self.assertFalse(os.path.exists(self.events) and os.path.getsize(self.events) > 0)

    def test_command_string_hook_fails_closed(self):
        completed = self.run_script(
            self.coordinator_script(begin_hook="echo injected")
        )
        self.assertNotEqual(0, completed.returncode)
        self.assertIn("not an executable file", completed.stderr)

    def test_nonzero_begin_hook_fails_before_query(self):
        begin = self.write_hook("begin.sh", "echo begin >> \"$EVENT_LOG\"\nexit 9\n")
        end = self.write_hook("end.sh", "echo end >> \"$EVENT_LOG\"\n")
        completed = self.run_script(
            self.coordinator_script(begin_hook=begin, end_hook=end)
        )
        self.assertNotEqual(0, completed.returncode)
        self.assertEqual(
            ["stop", "sync", "drop", "start", "sync", "drop", "begin"],
            self.event_lines(),
        )

    def test_begin_after_restart_and_end_before_merge(self):
        begin = self.write_hook("begin.sh", "echo begin >> \"$EVENT_LOG\"\n")
        end = self.write_hook("end.sh", "echo end >> \"$EVENT_LOG\"\n")
        completed = self.run_script(
            self.coordinator_script(begin_hook=begin, end_hook=end)
        )
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertEqual(
            [
                "stop",
                "sync",
                "drop",
                "start",
                "sync",
                "drop",
                "begin",
                f"query:{self.Q1}:1/2",
                "stop",
                "sync",
                "drop",
                "start",
                "sync",
                "drop",
                f"query:{self.Q2}:2/2",
                "end",
                "merge",
            ],
            self.event_lines(),
        )
        with open(self.out) as f:
            result = json.load(f)
        hooks = result["query_fragment_posture"]["query_phase_hooks"]
        self.assertEqual(begin, hooks["begin"]["path"])
        self.assertEqual(end, hooks["end"]["path"])
        self.assertEqual(0, hooks["begin"]["exit_code"])
        self.assertEqual(0, hooks["end"]["exit_code"])
        self.assertEqual(1, hooks["begin"]["query_index"])
        self.assertEqual(2, hooks["end"]["query_index"])
        self.assertNotIn("ebs", json.dumps(hooks).lower())

    def test_end_hook_runs_after_query_failure(self):
        begin = self.write_hook("begin.sh", "echo begin >> \"$EVENT_LOG\"\n")
        end = self.write_hook("end.sh", "echo end >> \"$EVENT_LOG\"\n")
        completed = self.run_script(
            self.coordinator_script(
                begin_hook=begin, end_hook=end, fail_query=self.Q2
            )
        )
        self.assertNotEqual(0, completed.returncode)
        self.assertIn("end", self.event_lines())
        self.assertNotIn("merge", self.event_lines())
        self.assertEqual(
            [
                "stop",
                "sync",
                "drop",
                "start",
                "sync",
                "drop",
                "begin",
                f"query:{self.Q1}:1/2",
                "stop",
                "sync",
                "drop",
                "start",
                "sync",
                "drop",
                f"query:{self.Q2}:2/2",
                "end",
            ],
            self.event_lines(),
        )

    def test_nonzero_end_hook_fails_closed_before_merge(self):
        begin = self.write_hook("begin.sh", "echo begin >> \"$EVENT_LOG\"\n")
        end = self.write_hook("end.sh", "echo end >> \"$EVENT_LOG\"\nexit 3\n")
        completed = self.run_script(
            self.coordinator_script(begin_hook=begin, end_hook=end)
        )
        self.assertNotEqual(0, completed.returncode)
        self.assertEqual("end", self.event_lines()[-1])
        self.assertNotIn("merge", self.event_lines())

    def test_end_hook_failure_does_not_hide_query_failure(self):
        begin = self.write_hook("begin.sh", "echo begin >> \"$EVENT_LOG\"\n")
        end = self.write_hook("end.sh", "echo end >> \"$EVENT_LOG\"\nexit 3\n")
        completed = self.run_script(
            self.coordinator_script(
                begin_hook=begin, end_hook=end, fail_query=self.Q1
            )
        )
        self.assertNotEqual(0, completed.returncode)
        self.assertIn("end", self.event_lines())
        self.assertNotIn("merge", self.event_lines())


if __name__ == "__main__":
    unittest.main()
