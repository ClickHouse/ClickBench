import importlib.util
import json
import pathlib
import tempfile
import unittest
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).parents[1]
MODULE_PATH = ROOT / "tools" / "plan-adapter-version-benchmarks.py"

spec = importlib.util.spec_from_file_location("plan_adapter_version_benchmarks", MODULE_PATH)
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)

NOW = datetime(2026, 9, 1, tzinfo=timezone.utc)


def write_pins(root):
    files = {
        "prometheus/benchmark.sh": 'VERSION="${BENCH_PROM_VERSION:-3.13.2}"\n',
        "mimir/benchmark.sh": 'VERSION="${BENCH_MIMIR_VERSION:-3.1.4}"\n',
        "cortex/benchmark.sh": 'VERSION="${BENCH_CORTEX_VERSION:-1.21.1}"\n',
        "victoriametrics-single/benchmark.sh": 'VERSION="${BENCH_VM_VERSION:-1.149.0}"\n',
        "victoriametrics-cluster/benchmark.sh": 'VERSION="${BENCH_VM_VERSION:-1.149.0}"\n',
        "elasticsearch/benchmark.sh": 'VERSION="${BENCH_ES_VERSION:-9.5.2}"\n',
        "thanos/benchmark.sh": (
            'VERSION="${BENCH_THANOS_VERSION:-0.42.4}"\n'
            'PROM_VERSION="${BENCH_THANOS_PROM_VERSION:-3.13.2}"\n'
        ),
    }
    for rel, text in files.items():
        path = pathlib.Path(root) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def write_result(root, adapter, size, date, machine, version, *, ingest=None, queries=True):
    path = pathlib.Path(root) / adapter / "results" / size / date / f"{machine}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "backend": adapter,
        "version": version,
        "queries": [{"name": "q1", "latencies": [1.0]}] if queries else [],
    }
    if ingest is not None:
        data["topology"] = {
            "ingest": f"prometheus {ingest} remote-write receiver (same posture as the prometheus adapter)"
        }
    path.write_text(json.dumps(data))
    return path


class FakeGitHub:
    def __init__(self, runs=None):
        self._runs = list(runs or [])
        self.bench_repo = "ClickHouse/ClickBench"
        self.run_calls = 0

    def list_benchmark_runs(self, *, limit=100):
        self.run_calls += 1
        return list(self._runs)


TAGS = {
    "prometheus/prometheus": "v3.14.0",
    "grafana/mimir": "mimir-3.1.4",
    "cortexproject/cortex": "v1.21.1",
    "VictoriaMetrics/VictoriaMetrics": "v1.149.0",
    "thanos-io/thanos": "v0.42.4",
    "elastic/elasticsearch": "v9.5.2",
}


def releases(*tags):
    return [{"tag_name": tag, "draft": False, "prerelease": False} for tag in tags]


def github_releases(repo):
    return releases(TAGS[repo])


def tags_to_releases(tag_fn):
    """Adapt a one-tag-per-repo test hook to the releases payload."""

    def inner(repo):
        return releases(tag_fn(repo))

    return inner


def plan(root, *, sizes=None, adapters=None, runs=None, tags=None, payload=None, force=False):
    if payload is None:
        payload = tags_to_releases(tags) if tags else github_releases
    return planner.plan_pairs(
        root=root,
        sizes=sizes or ["S"],
        client=FakeGitHub(runs=runs),
        github_releases=payload,
        adapters=adapters,
        now=NOW,
        force=force,
    )


class VersionPlanTests(unittest.TestCase):
    def test_strip_result_prefix(self):
        self.assertEqual(
            planner.strip_result_prefix("prometheus-3.13.2", "prometheus-"),
            "3.13.2",
        )
        self.assertIsNone(planner.strip_result_prefix(None, "prometheus-"))

    def test_parse_ingest_prometheus(self):
        self.assertEqual(
            planner.parse_ingest_prometheus(
                {
                    "topology": {
                        "ingest": "prometheus 3.13.2 remote-write receiver (same posture as the prometheus adapter)"
                    }
                }
            ),
            "3.13.2",
        )
    def test_all_adapters_is_the_default(self):
        self.assertEqual(planner.selected_adapters("ALL"), planner.ADAPTER_ORDER)
        self.assertEqual(planner.selected_adapters(""), planner.ADAPTER_ORDER)
        args = planner.parse_args(["--size", "ALL"])
        self.assertEqual(args.adapter, "ALL")
        self.assertEqual(args.size, "ALL")

    def test_one_product_expands_to_its_adapters(self):
        self.assertEqual(
            planner.selected_adapters("prometheus"),
            ("prometheus", "thanos", "thanos-query-frontend"),
        )
        self.assertEqual(
            planner.selected_adapters("thanos"),
            ("thanos", "thanos-query-frontend"),
        )
        self.assertEqual(
            planner.selected_adapters("victoriametrics"),
            ("victoriametrics-single", "victoriametrics-cluster"),
        )
        self.assertEqual(planner.selected_adapters("mimir"), ("mimir",))
        args = planner.parse_args(["--size", "ALL", "--adapter", "mimir"])
        self.assertEqual(args.adapter, "mimir")

    def test_adapter_directory_is_not_a_product(self):
        with self.assertRaises(ValueError):
            planner.selected_adapters("victoriametrics-single")
        with self.assertRaises(ValueError):
            planner.selected_adapters("clickhouse")

    def test_stale_when_latest_newer_than_board(self):
        with tempfile.TemporaryDirectory() as root:
            write_pins(root)
            write_result(
                root, "prometheus", "S", "20260828", "m7g-xlarge", "prometheus-3.13.2"
            )
            result = plan(root, adapters=("prometheus",))
            self.assertEqual(len(result["pairs"]), 1)
            pair = result["pairs"][0]
            self.assertEqual(pair["reason"], "stale")
            self.assertEqual(pair["systems"], "prometheus")
            self.assertEqual(pair["adapter_versions"], "BENCH_PROM_VERSION=3.14.0")
            self.assertEqual(pair["board"]["BENCH_PROM_VERSION"], "3.13.2")

    def test_current_when_board_matches_target(self):
        with tempfile.TemporaryDirectory() as root:
            write_pins(root)
            write_result(
                root, "prometheus", "S", "20260828", "m7g-xlarge", "prometheus-3.14.0"
            )
            result = plan(root, adapters=("prometheus",))
            self.assertEqual(result["pairs"], [])
            self.assertEqual(result["skipped"][0]["reason"], "current")

    def test_never_downgrade_pin(self):
        with tempfile.TemporaryDirectory() as root:
            write_pins(root)
            write_result(
                root, "prometheus", "S", "20260828", "m7g-xlarge", "prometheus-3.13.2"
            )

            def older(repo):
                return "v3.12.0" if repo == "prometheus/prometheus" else TAGS[repo]

            result = plan(root, adapters=("prometheus",), tags=older)
            self.assertEqual(result["pairs"], [])
            skipped = result["skipped"][0]
            self.assertEqual(skipped["reason"], "current")
            self.assertEqual(skipped["target"]["BENCH_PROM_VERSION"], "3.13.2")

    def test_missing_result_is_bootstrap(self):
        with tempfile.TemporaryDirectory() as root:
            write_pins(root)
            result = plan(root, adapters=("prometheus",))
            self.assertEqual(len(result["pairs"]), 1)
            self.assertEqual(result["pairs"][0]["reason"], "bootstrap")
            self.assertEqual(result["bootstrap"][0]["systems"], "prometheus")

    def test_vm_release_fans_out_to_single_and_cluster(self):
        with tempfile.TemporaryDirectory() as root:
            write_pins(root)
            write_result(
                root,
                "victoriametrics-single",
                "S",
                "20260828",
                "m7g-xlarge",
                "victoria-metrics-1.149.0",
            )
            write_result(
                root,
                "victoriametrics-cluster",
                "S",
                "20260828",
                "m7g-xlarge",
                "victoria-metrics-cluster-1.149.0",
            )

            def newer_vm(repo):
                if repo == "VictoriaMetrics/VictoriaMetrics":
                    return "v1.150.0"
                return TAGS[repo]

            result = plan(
                root,
                adapters=("victoriametrics-single", "victoriametrics-cluster"),
                tags=newer_vm,
            )
            systems = {pair["systems"] for pair in result["pairs"]}
            self.assertEqual(
                systems, {"victoriametrics-single", "victoriametrics-cluster"}
            )
            self.assertTrue(
                all(pair["target"]["BENCH_VM_VERSION"] == "1.150.0" for pair in result["pairs"])
            )

    def test_thanos_stale_on_ingest_prometheus(self):
        with tempfile.TemporaryDirectory() as root:
            write_pins(root)
            write_result(
                root,
                "thanos",
                "S",
                "20260828",
                "m7g-xlarge",
                "thanos-0.42.4",
                ingest="3.13.2",
            )

            def newer_prom(repo):
                if repo == "prometheus/prometheus":
                    return "v3.14.0"
                return TAGS[repo]

            result = plan(root, adapters=("thanos",), tags=newer_prom)
            self.assertEqual(len(result["pairs"]), 1)
            pair = result["pairs"][0]
            self.assertEqual(pair["reason"], "stale")
            self.assertIn("BENCH_THANOS_PROM_VERSION=3.14.0", pair["adapter_versions"])
            self.assertIn("BENCH_THANOS_VERSION=0.42.4", pair["adapter_versions"])

    def test_inflight_skips_stale_pair(self):
        with tempfile.TemporaryDirectory() as root:
            write_pins(root)
            write_result(
                root, "prometheus", "S", "20260828", "m7g-xlarge", "prometheus-3.13.2"
            )
            runs = [
                {
                    "id": 1,
                    "title": "Benchmark prometheus (size S) from ClickHouse/ClickBench@main",
                    "status": "in_progress",
                    "created_at": "2026-09-01T00:00:00Z",
                    "url": "https://example.test/run/1",
                }
            ]
            result = plan(root, adapters=("prometheus",), runs=runs)
            self.assertEqual(result["pairs"], [])
            self.assertEqual(result["skipped"][0]["reason"], "in_flight")

    def test_force_dispatches_current_pair(self):
        with tempfile.TemporaryDirectory() as root:
            write_pins(root)
            write_result(
                root, "prometheus", "S", "20260828", "m7g-xlarge", "prometheus-3.14.0"
            )
            result = plan(root, adapters=("prometheus",), force=True)
            self.assertEqual(len(result["pairs"]), 1)
            pair = result["pairs"][0]
            self.assertEqual(pair["reason"], "forced")
            self.assertEqual(pair["adapter_versions"], "BENCH_PROM_VERSION=3.14.0")
            self.assertEqual(result["skipped"], [])

    def test_force_still_upgrades_when_latest_is_newer(self):
        with tempfile.TemporaryDirectory() as root:
            write_pins(root)
            write_result(
                root, "prometheus", "S", "20260828", "m7g-xlarge", "prometheus-3.13.2"
            )
            result = plan(root, adapters=("prometheus",), force=True)
            self.assertEqual(len(result["pairs"]), 1)
            pair = result["pairs"][0]
            self.assertEqual(pair["reason"], "stale")
            self.assertEqual(pair["adapter_versions"], "BENCH_PROM_VERSION=3.14.0")
            self.assertEqual(pair["board"]["BENCH_PROM_VERSION"], "3.13.2")

    def test_force_dispatches_despite_inflight(self):
        with tempfile.TemporaryDirectory() as root:
            write_pins(root)
            write_result(
                root, "prometheus", "S", "20260828", "m7g-xlarge", "prometheus-3.13.2"
            )
            runs = [
                {
                    "id": 1,
                    "title": "Benchmark prometheus (size S) from ClickHouse/ClickBench@main",
                    "status": "in_progress",
                    "created_at": "2026-09-01T00:00:00Z",
                    "url": "https://example.test/run/1",
                }
            ]
            client = FakeGitHub(runs=runs)
            result = planner.plan_pairs(
                root=root,
                sizes=["S"],
                client=client,
                github_releases=github_releases,
                adapters=("prometheus",),
                now=NOW,
                force=True,
            )
            self.assertEqual(len(result["pairs"]), 1)
            self.assertEqual(result["pairs"][0]["reason"], "stale")
            self.assertEqual(client.run_calls, 0)
            self.assertEqual(result["skipped"], [])

    def test_parse_args_records_force(self):
        args = planner.parse_args(["--size", "ALL", "--force"])
        self.assertTrue(args.force)
        args_default = planner.parse_args(["--size", "S"])
        self.assertFalse(args_default.force)

    def test_format_adapter_versions_rejects_junk(self):
        with self.assertRaises(planner.DiscoverError):
            planner.format_adapter_versions({"BENCH_PROM_VERSION": "3.14.0;rm"})


class DiscoveryTests(unittest.TestCase):
    def discover(self, payload, *, repo="x/y", tag_prefix="v"):
        return planner.discover_github_version(
            repo=repo,
            tag_prefix=tag_prefix,
            github_releases=lambda _repo: payload,
        )

    def test_highest_semver_beats_newer_maintenance_release(self):
        # GitHub releases/latest answers v9.4.6 here, because elastic
        # published it after 9.5.2. The highest stable line is 9.5.2.
        payload = releases("v9.4.6", "v8.19.21", "v9.5.2", "v9.5.1", "v9.4.5")
        self.assertEqual(self.discover(payload), "9.5.2")

    def test_release_order_does_not_decide(self):
        ordered = releases("v1.148.3", "v1.151.0", "v1.136.15")
        reversed_order = releases("v1.136.15", "v1.151.0", "v1.148.3")
        self.assertEqual(self.discover(ordered), "1.151.0")
        self.assertEqual(self.discover(reversed_order), "1.151.0")

    def test_prerelease_flag_is_rejected(self):
        payload = releases("v3.13.2")
        payload.append({"tag_name": "v3.14.0-rc.0", "draft": False, "prerelease": True})
        self.assertEqual(self.discover(payload), "3.13.2")

    def test_prerelease_tag_rejected_without_the_flag(self):
        # thanos-io/thanos carries a stable-flagged tag that reads as a
        # prerelease, and version_key would rank 3.2.0-rc.0 above 3.2.0.
        payload = releases("mimir-3.2.0", "mimir-3.2.1-rc.0")
        self.assertEqual(self.discover(payload, tag_prefix="mimir-"), "3.2.0")

    def test_draft_is_rejected(self):
        payload = releases("v1.0.0")
        payload.append({"tag_name": "v2.0.0", "draft": True, "prerelease": False})
        self.assertEqual(self.discover(payload), "1.0.0")

    def test_no_stable_release_raises(self):
        with self.assertRaises(planner.DiscoverError):
            self.discover([{"tag_name": "v1.0.0-rc.1", "draft": False, "prerelease": True}])

    def test_elasticsearch_resolves_from_github(self):
        with tempfile.TemporaryDirectory() as root:
            write_pins(root)
            write_result(
                root,
                "elasticsearch",
                "S",
                "20260828",
                "m7g-xlarge",
                "elasticsearch-9.5.2",
            )

            def payload(repo):
                self.assertEqual(repo, "elastic/elasticsearch")
                return releases("v9.4.6", "v9.5.2", "v8.19.21")

            result = plan(root, adapters=("elasticsearch",), payload=payload)
            self.assertEqual(result["pairs"], [])
            self.assertEqual(result["skipped"][0]["reason"], "current")
            self.assertEqual(
                result["skipped"][0]["target"]["BENCH_ES_VERSION"], "9.5.2"
            )


if __name__ == "__main__":
    unittest.main()
