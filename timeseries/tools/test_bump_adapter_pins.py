import importlib.util
import json
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[1]
MODULE_PATH = ROOT / "tools" / "bump-adapter-pins.py"

spec = importlib.util.spec_from_file_location("bump_adapter_pins", MODULE_PATH)
bumper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bumper)

PROMETHEUS_PIN = """#!/usr/bin/env bash
# Prometheus benchmark target (pinned native release binary).
#
# Env knobs:
#   BENCH_PROM_VERSION     pinned release (default 3.13.2)
#   BENCH_PROM_PORT        listen port (default 19090)
VERSION="${BENCH_PROM_VERSION:-3.13.2}"
BIN_URL="https://example.test/v$VERSION/prometheus-$VERSION.tar.gz"
"""

THANOS_PIN = """#!/usr/bin/env bash
#   BENCH_THANOS_VERSION   pinned thanos release (default 0.42.4)
#   BENCH_THANOS_PROM_VERSION  pinned prometheus release for the ingest tier
VERSION="${BENCH_THANOS_VERSION:-0.42.4}"
PROM_VERSION="${BENCH_THANOS_PROM_VERSION:-3.13.2}"
"""

VM_PIN = 'VERSION="${BENCH_VM_VERSION:-1.149.0}"\n'


def write_pin(root, rel, text):
    path = pathlib.Path(root) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def write_result(root, adapter, size, date, machine, version, *, ingest=None, queries=True):
    path = pathlib.Path(root) / adapter / "results" / size / date / f"{machine}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "backend": adapter,
        "version": version,
        "queries": [{"name": "q1", "latencies": [1.0]}] if queries else [],
    }
    if ingest is not None:
        data["topology"] = {"ingest": f"prometheus {ingest} remote-write receiver"}
    path.write_text(json.dumps(data))
    return str(path.relative_to(root))


class AdapterOfTests(unittest.TestCase):
    def test_result_path_maps_to_adapter(self):
        self.assertEqual(
            bumper.adapter_of("prometheus/results/S/20260901/m7g-xlarge.json"),
            "prometheus",
        )

    def test_clickhouse_adapter_is_not_pinned_here(self):
        self.assertIsNone(
            bumper.adapter_of("clickhouse/results/S/20260901/m7g-xlarge.json")
        )

    def test_unrelated_path_is_ignored(self):
        self.assertIsNone(bumper.adapter_of("README.md"))


class BumpTests(unittest.TestCase):
    def test_pin_and_comment_move_together(self):
        with tempfile.TemporaryDirectory() as root:
            pin = write_pin(root, "prometheus/benchmark.sh", PROMETHEUS_PIN)
            result = write_result(
                root, "prometheus", "S", "20260901", "m7g-xlarge", "prometheus-3.14.0"
            )
            changes = bumper.bump_from_results(root, [result])
            self.assertEqual(list(changes), [str(pin)])
            self.assertEqual(changes[str(pin)], [("BENCH_PROM_VERSION", "3.13.2", "3.14.0")])
            text = pin.read_text()
            self.assertIn('VERSION="${BENCH_PROM_VERSION:-3.14.0}"', text)
            self.assertIn("BENCH_PROM_VERSION     pinned release (default 3.14.0)", text)
            # A comment for another knob keeps its own number.
            self.assertIn("BENCH_PROM_PORT        listen port (default 19090)", text)

    def test_older_result_never_lowers_the_pin(self):
        with tempfile.TemporaryDirectory() as root:
            pin = write_pin(root, "prometheus/benchmark.sh", PROMETHEUS_PIN)
            result = write_result(
                root, "prometheus", "S", "20260901", "m7g-xlarge", "prometheus-3.12.0"
            )
            self.assertEqual(bumper.bump_from_results(root, [result]), {})
            self.assertEqual(pin.read_text(), PROMETHEUS_PIN)

    def test_version_with_shell_characters_is_skipped(self):
        with tempfile.TemporaryDirectory() as root:
            pin = write_pin(root, "prometheus/benchmark.sh", PROMETHEUS_PIN)
            result = write_result(
                root, "prometheus", "S", "20260901", "m7g-xlarge",
                "prometheus-99.0.0$(touch /tmp/pwned)",
            )
            self.assertEqual(bumper.bump_from_results(root, [result]), {})
            self.assertEqual(pin.read_text(), PROMETHEUS_PIN)

    def test_equal_version_is_not_a_change(self):
        with tempfile.TemporaryDirectory() as root:
            pin = write_pin(root, "prometheus/benchmark.sh", PROMETHEUS_PIN)
            result = write_result(
                root, "prometheus", "S", "20260901", "m7g-xlarge", "prometheus-3.13.2"
            )
            self.assertEqual(bumper.bump_from_results(root, [result]), {})
            self.assertEqual(pin.read_text(), PROMETHEUS_PIN)

    def test_second_run_is_idempotent(self):
        with tempfile.TemporaryDirectory() as root:
            pin = write_pin(root, "prometheus/benchmark.sh", PROMETHEUS_PIN)
            result = write_result(
                root, "prometheus", "S", "20260901", "m7g-xlarge", "prometheus-3.14.0"
            )
            bumper.bump_from_results(root, [result])
            first = pin.read_text()
            self.assertEqual(bumper.bump_from_results(root, [result]), {})
            self.assertEqual(pin.read_text(), first)

    def test_incomplete_result_does_not_move_the_pin(self):
        with tempfile.TemporaryDirectory() as root:
            pin = write_pin(root, "prometheus/benchmark.sh", PROMETHEUS_PIN)
            result = write_result(
                root,
                "prometheus",
                "S",
                "20260901",
                "m7g-xlarge",
                "prometheus-3.14.0",
                queries=False,
            )
            self.assertEqual(bumper.bump_from_results(root, [result]), {})
            self.assertEqual(pin.read_text(), PROMETHEUS_PIN)

    def test_thanos_moves_both_knobs(self):
        with tempfile.TemporaryDirectory() as root:
            pin = write_pin(root, "thanos/benchmark.sh", THANOS_PIN)
            result = write_result(
                root,
                "thanos",
                "S",
                "20260901",
                "m7g-xlarge",
                "thanos-0.43.0",
                ingest="3.14.0",
            )
            changes = bumper.bump_from_results(root, [result])
            self.assertEqual(
                sorted(changes[str(pin)]),
                [
                    ("BENCH_THANOS_PROM_VERSION", "3.13.2", "3.14.0"),
                    ("BENCH_THANOS_VERSION", "0.42.4", "0.43.0"),
                ],
            )
            text = pin.read_text()
            self.assertIn('VERSION="${BENCH_THANOS_VERSION:-0.43.0}"', text)
            self.assertIn('PROM_VERSION="${BENCH_THANOS_PROM_VERSION:-3.14.0}"', text)
            self.assertIn("pinned thanos release (default 0.43.0)", text)

    def test_thanos_and_query_frontend_share_one_file(self):
        with tempfile.TemporaryDirectory() as root:
            pin = write_pin(root, "thanos/benchmark.sh", THANOS_PIN)
            first = write_result(
                root, "thanos", "S", "20260901", "m7g-xlarge", "thanos-0.43.0", ingest="3.14.0"
            )
            second = write_result(
                root,
                "thanos-query-frontend",
                "S",
                "20260901",
                "m7g-xlarge",
                "thanos-0.43.0",
                ingest="3.14.0",
            )
            changes = bumper.bump_from_results(root, [first, second])
            # The shared file is reported once, not once per adapter.
            self.assertEqual(list(changes), [str(pin)])
            self.assertEqual(len(changes[str(pin)]), 2)

    def test_cluster_result_prefix_is_stripped(self):
        with tempfile.TemporaryDirectory() as root:
            pin = write_pin(root, "victoriametrics-cluster/benchmark.sh", VM_PIN)
            result = write_result(
                root,
                "victoriametrics-cluster",
                "S",
                "20260901",
                "m7g-xlarge",
                "victoria-metrics-cluster-1.151.0",
            )
            bumper.bump_from_results(root, [result])
            self.assertEqual(pin.read_text(), 'VERSION="${BENCH_VM_VERSION:-1.151.0}"\n')

    def test_dry_run_reports_without_writing(self):
        with tempfile.TemporaryDirectory() as root:
            pin = write_pin(root, "prometheus/benchmark.sh", PROMETHEUS_PIN)
            result = write_result(
                root, "prometheus", "S", "20260901", "m7g-xlarge", "prometheus-3.14.0"
            )
            changes = bumper.bump_from_results(root, [result], dry_run=True)
            self.assertEqual(changes[str(pin)], [("BENCH_PROM_VERSION", "3.13.2", "3.14.0")])
            self.assertEqual(pin.read_text(), PROMETHEUS_PIN)


if __name__ == "__main__":
    unittest.main()
