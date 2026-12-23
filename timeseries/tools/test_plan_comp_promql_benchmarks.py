import importlib.util
import json
import pathlib
import tempfile
import unittest
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).parents[1]
MODULE_PATH = ROOT / "tools" / "plan-comp-promql-benchmarks.py"

spec = importlib.util.spec_from_file_location("plan_comp_promql_benchmarks", MODULE_PATH)
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)

OLD = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
NEW = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
MERGE_NEW = "cccccccccccccccccccccccccccccccccccccccc"
MERGE_OLD = "dddddddddddddddddddddddddddddddddddddddd"


def write_result(root, adapter, size, date, machine, git_hash, queries=True):
    path = pathlib.Path(root) / adapter / "results" / size / date / f"{machine}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "backend": adapter,
        "git_hash": git_hash,
        "queries": [{"name": "q1", "latencies": [1.0]}] if queries else [],
    }
    path.write_text(json.dumps(data))
    return path


class FakeGitHub(planner.GitHubClient):
    def __init__(self, prs, contains, related=True, runs=None):
        self._prs = prs
        self._contains = contains
        self._related = related
        self._runs = list(runs or [])
        self.repo = "ClickHouse/ClickHouse"
        self.bench_repo = "ClickHouse/ClickBench"
        self.compare_calls = []
        self.range_calls = []
        self.run_calls = 0

    def compare_status(self, base, head):
        self.compare_calls.append((base, head))
        if not self._related and {base, head} == {OLD, NEW}:
            raise planner.GitHubNotFound("unrelated")
        key = (base, head)
        if key not in self._contains:
            raise planner.GitHubNotFound(f"missing {base}...{head}")
        return self._contains[key]

    def commits_between(self, previous, current):
        self.range_calls.append((previous, current))
        try:
            self.compare_status(previous, current)
        except planner.GitHubNotFound as error:
            raise planner.NotAnAncestor("unrelated") from error
        return {
            commit
            for commit in (MERGE_NEW, MERGE_OLD)
            if self._contains.get((commit, current)) in {"ahead", "identical"}
            and self._contains.get((commit, previous)) not in {"ahead", "identical"}
        }

    def list_merged_comp_promql(self, *, limit, search_window_days):
        return list(self._prs)

    def list_benchmark_runs(self, *, limit=planner.DEFAULT_RUN_LIMIT):
        self.run_calls += 1
        return list(self._runs)


PR_NEW = {
    "number": 116932,
    "title": "Parallelize PromQL selector scans",
    "url": "https://github.com/ClickHouse/ClickHouse/pull/116932",
    "merged_at": "2026-08-31T00:00:00Z",
    "merge_commit": MERGE_NEW,
}
PR_OLD = {
    "number": 116518,
    "title": "metadata API",
    "url": "https://github.com/ClickHouse/ClickHouse/pull/116518",
    "merged_at": "2026-08-29T00:00:00Z",
    "merge_commit": MERGE_OLD,
}


def contains_map(*, new_has=(), old_has=()):
    mapping = {(OLD, NEW): "ahead"}
    for commit in new_has:
        mapping[(commit, NEW)] = "ahead"
    for commit in old_has:
        mapping[(commit, OLD)] = "ahead"
    return mapping


class PlanTests(unittest.TestCase):
    def test_previous_hash_ahead_of_current_has_no_new_commits(self):
        class BehindGitHub(planner.GitHubClient):
            def _get(self, url):
                return {"status": "behind", "total_commits": 0, "commits": []}

        client = BehindGitHub(token="test")
        self.assertEqual(client.commits_between(OLD, NEW), set())

    def test_newest_complete_board_result(self):
        with tempfile.TemporaryDirectory() as root:
            write_result(root, "clickhouse", "S", "20260827", "m7g-xlarge", OLD)
            newest = write_result(
                root, "clickhouse", "S", "20260828", "m7g-xlarge", NEW
            )
            write_result(
                root,
                "clickhouse",
                "S",
                "20260829",
                "m7g-xlarge",
                OLD,
                queries=False,
            )
            write_result(
                root, "clickhouse", "S", "20260828", "c6a-xlarge", OLD
            )
            path, data = planner.newest_complete_result(
                root, "clickhouse", "S", "m7g-xlarge"
            )
            self.assertEqual(path, str(newest))
            self.assertEqual(data["git_hash"], NEW)

    def test_size_s_versus_all(self):
        self.assertEqual(planner.selected_sizes("S"), ["S"])
        self.assertEqual(planner.selected_sizes("ALL"), ["S", "M", "L", "XL", "XXL"])

    def test_missing_git_hash_is_bootstrap(self):
        with tempfile.TemporaryDirectory() as root:
            write_result(
                root, "clickhouse", "S", "20260828", "m7g-xlarge", None
            )
            client = FakeGitHub([PR_NEW], contains_map(new_has=[MERGE_NEW]))
            plan = planner.plan_pairs(
                root=root,
                sizes=["S"],
                current_git_hash=NEW,
                client=client,
            )
            self.assertEqual(len(plan["pairs"]), 1)
            self.assertEqual({p["systems"] for p in plan["pairs"]}, set(planner.ADAPTERS))
            self.assertTrue(all(p["reason"] == "bootstrap" for p in plan["pairs"]))
            self.assertEqual(plan["pairs"][0]["prs"][0]["number"], 116932)
            self.assertEqual(client.compare_calls, [(MERGE_NEW, NEW)])

    def test_stale_only_when_pr_in_current_not_previous(self):
        with tempfile.TemporaryDirectory() as root:
            write_result(
                root, "clickhouse", "S", "20260828", "m7g-xlarge", OLD
            )
            client = FakeGitHub(
                [PR_NEW, PR_OLD],
                contains_map(new_has=[MERGE_NEW, MERGE_OLD], old_has=[MERGE_OLD]),
            )
            plan = planner.plan_pairs(
                root=root,
                sizes=["S"],
                current_git_hash=NEW,
                client=client,
            )
            self.assertEqual(len(plan["pairs"]), 1)
            self.assertEqual(plan["pairs"][0]["reason"], "stale")
            numbers = {pr["number"] for pr in plan["pairs"][0]["prs"]}
            self.assertEqual(numbers, {116932})
            self.assertEqual(client.range_calls, [(OLD, NEW)])

    def test_no_dispatch_when_previous_includes_all_prs(self):
        with tempfile.TemporaryDirectory() as root:
            write_result(
                root, "clickhouse", "S", "20260828", "m7g-xlarge", OLD
            )
            client = FakeGitHub(
                [PR_OLD],
                contains_map(new_has=[MERGE_OLD], old_has=[MERGE_OLD]),
            )
            plan = planner.plan_pairs(
                root=root,
                sizes=["S"],
                current_git_hash=NEW,
                client=client,
            )
            self.assertEqual(plan["pairs"], [])
            self.assertEqual(len(plan["skipped"]), 1)
            self.assertEqual(plan["skipped"][0]["reason"], "current")
            self.assertEqual(client.range_calls, [(OLD, NEW)])

    def test_same_hash_skips_without_compare(self):
        with tempfile.TemporaryDirectory() as root:
            write_result(
                root, "clickhouse", "S", "20260828", "m7g-xlarge", NEW
            )
            client = FakeGitHub([], {})
            plan = planner.plan_pairs(
                root=root,
                sizes=["S"],
                current_git_hash=NEW,
                client=client,
            )
            self.assertEqual(plan["pairs"], [])
            self.assertTrue(all(p["reason"] == "same_git_hash" for p in plan["skipped"]))

    def test_fail_closed_invalid_current_hash(self):
        client = FakeGitHub([], {})
        with self.assertRaises(planner.GitHubError):
            planner.plan_pairs(
                root=".",
                sizes=["S"],
                current_git_hash="not-a-sha",
                client=client,
            )

    def test_off_master_board_hash_dispatches_a_rerun(self):
        with tempfile.TemporaryDirectory() as root:
            write_result(
                root, "clickhouse", "S", "20260828", "m7g-xlarge", OLD
            )
            client = FakeGitHub(
                [PR_NEW], contains_map(new_has=[MERGE_NEW]), related=False
            )
            plan = planner.plan_pairs(
                root=root,
                sizes=["S"],
                current_git_hash=NEW,
                client=client,
                inflight_guard=False,
            )
            self.assertEqual(len(plan["pairs"]), 1)
            self.assertTrue(all(p["reason"] == "off_master" for p in plan["pairs"]))
            self.assertTrue(all(p["prs"] == [] for p in plan["pairs"]))
            self.assertEqual(plan["skipped"], [])
            # One compare per distinct previous hash, not one per pair.
            self.assertEqual(client.range_calls, [(OLD, NEW)])

    def test_off_master_summary_names_the_rerun(self):
        with tempfile.TemporaryDirectory() as root:
            write_result(
                root, "clickhouse", "S", "20260828", "m7g-xlarge", OLD
            )
            client = FakeGitHub(
                [PR_NEW], contains_map(new_has=[MERGE_NEW]), related=False
            )
            plan = planner.plan_pairs(
                root=root,
                sizes=["S"],
                current_git_hash=NEW,
                client=client,
                inflight_guard=False,
            )
        summary = planner.render_summary(plan)
        self.assertIn("off_master", summary)
        self.assertIn("not an ancestor of the current master binary", summary)

    def test_one_off_master_pair_does_not_stop_the_others(self):
        with tempfile.TemporaryDirectory() as root:
            write_result(
                root, "clickhouse", "S", "20260828", "m7g-xlarge", OLD
            )
            write_result(
                root, "clickhouse", "M", "20260828", "m7g-2xlarge", NEW
            )

            class PartlyUnrelatedGitHub(FakeGitHub):
                def compare_status(self, base, head):
                    self.compare_calls.append((base, head))
                    if (base, head) == (OLD, NEW):
                        raise planner.GitHubNotFound("unrelated")
                    key = (base, head)
                    if key not in self._contains:
                        raise planner.GitHubNotFound(f"missing {base}...{head}")
                    return self._contains[key]

            client = PartlyUnrelatedGitHub([PR_NEW], contains_map(new_has=[MERGE_NEW]))
            plan = planner.plan_pairs(
                root=root,
                sizes=["S", "M"],
                current_git_hash=NEW,
                client=client,
                inflight_guard=False,
            )
        reasons = {(p["systems"], p["size"]): p["reason"] for p in plan["pairs"]}
        self.assertEqual(reasons, {("clickhouse", "S"): "off_master"})
        skipped = {(p["systems"], p["size"]): p["reason"] for p in plan["skipped"]}
        self.assertEqual(skipped, {("clickhouse", "M"): "same_git_hash"})

    def test_fail_closed_on_a_github_failure(self):
        with tempfile.TemporaryDirectory() as root:
            write_result(
                root, "clickhouse", "S", "20260828", "m7g-xlarge", OLD
            )

            class FailingGitHub(FakeGitHub):
                def commits_between(self, previous, current):
                    raise planner.GitHubError("compare returned 502")

            client = FailingGitHub([PR_NEW], contains_map(new_has=[MERGE_NEW]))
            with self.assertRaises(planner.GitHubError) as caught:
                planner.plan_pairs(
                    root=root,
                    sizes=["S"],
                    current_git_hash=NEW,
                    client=client,
                )
        self.assertNotIsInstance(caught.exception, planner.NotAnAncestor)


NOW = datetime(2026, 8, 31, 22, 15, tzinfo=timezone.utc)


def manual_run(
    *,
    systems="clickhouse",
    size="S",
    status="completed",
    created="2026-08-31T21:42:55Z",
    run_id=33442739145,
):
    return {
        "id": run_id,
        "title": f"Benchmark {systems} (size {size}) from ClickHouse/ClickBench@main",
        "status": status,
        "created_at": created,
        "url": f"https://github.com/ClickHouse/ClickBench/actions/runs/{run_id}",
    }


class InflightGuardTests(unittest.TestCase):
    def test_title_matches_size_and_adapter(self):
        title = manual_run()["title"]
        self.assertTrue(
            planner.run_covers_pair(title, size="S", adapter="clickhouse")
        )
        self.assertFalse(
            planner.run_covers_pair(title, size="M", adapter="clickhouse")
        )
        self.assertFalse(
            planner.run_covers_pair(title, size="S", adapter="prometheus")
        )

    def test_default_league_title_covers_every_adapter(self):
        title = manual_run(systems="the default league")["title"]
        for adapter in planner.ADAPTERS:
            self.assertTrue(planner.run_covers_pair(title, size="S", adapter=adapter))

    def test_multi_system_title_covers_each_named_system(self):
        title = manual_run(systems="clickhouse victoriametrics-single")["title"]
        self.assertTrue(
            planner.run_covers_pair(title, size="S", adapter="clickhouse")
        )
        self.assertFalse(
            planner.run_covers_pair(title, size="S", adapter="prometheus")
        )

    def test_queued_run_holds_machine_regardless_of_age(self):
        run = manual_run(status="queued", created="2026-01-01T00:00:00Z")
        self.assertTrue(planner.run_holds_machine(run, now=NOW, window_s=60))

    def test_queued_run_before_missing_pr_does_not_hold_machine(self):
        run = manual_run(status="queued", created="2026-08-30T23:59:59Z")
        self.assertFalse(
            planner.run_holds_machine(
                run,
                now=NOW,
                window_s=86400,
                not_before=datetime(2026, 8, 31, tzinfo=timezone.utc),
            )
        )

    def test_finished_run_holds_machine_inside_the_window(self):
        run = manual_run(created="2026-08-31T21:42:55Z")
        self.assertTrue(planner.run_holds_machine(run, now=NOW, window_s=3600))
        self.assertFalse(planner.run_holds_machine(run, now=NOW, window_s=600))

    def test_unreadable_timestamp_fails_the_plan(self):
        run = manual_run(created="not-a-time")
        with self.assertRaises(planner.GitHubError):
            planner.run_holds_machine(run, now=NOW, window_s=1)

    def test_latest_missing_pr_sets_the_coverage_cutoff(self):
        self.assertEqual(
            planner.latest_pr_merge_time([PR_OLD, PR_NEW]),
            datetime(2026, 8, 31, tzinfo=timezone.utc),
        )

    def test_unreadable_pr_merge_time_fails_the_plan(self):
        with self.assertRaises(planner.GitHubError):
            planner.latest_pr_merge_time([{**PR_NEW, "merged_at": "not-a-time"}])

    def test_window_defaults_to_size_timeout_plus_collection(self):
        expected = 172800 + planner.COLLECTION_ALLOWANCE_S
        self.assertEqual(planner.inflight_window_s("S"), expected)
        self.assertEqual(planner.inflight_window_s("S", 2), 7200)

    def test_bootstrap_pair_is_not_dispatched_twice(self):
        with tempfile.TemporaryDirectory() as root:
            for adapter in planner.ADAPTERS:
                write_result(root, adapter, "S", "20260831", "m7g-xlarge", None)
            runs = [
                manual_run(systems="clickhouse", run_id=33442739145),
                manual_run(systems="clickhouse", run_id=33442741753),
            ]
            client = FakeGitHub([PR_NEW], contains_map(new_has=[MERGE_NEW]), runs=runs)
            plan = planner.plan_pairs(
                root=root,
                sizes=["S"],
                current_git_hash=NEW,
                client=client,
                now=NOW,
            )
            self.assertEqual(plan["pairs"], [])
            self.assertEqual(len(plan["skipped"]), 1)
            self.assertTrue(all(p["reason"] == "in_flight" for p in plan["skipped"]))
            self.assertEqual(
                plan["skipped"][0]["in_flight_run"]["id"], 33442739145
            )
            self.assertEqual(client.run_calls, 1)
            self.assertEqual(client.compare_calls, [(MERGE_NEW, NEW)])

    def test_pre_merge_runs_do_not_cover_larger_bootstrap_pairs(self):
        sizes = {
            "L": "m7g-4xlarge",
            "XL": "m7g-8xlarge",
            "XXL": "m7g-16xlarge",
        }
        runs = []
        run_id = 33403995522
        with tempfile.TemporaryDirectory() as root:
            for size, machine in sizes.items():
                for adapter in planner.ADAPTERS:
                    write_result(root, adapter, size, "20260831", machine, None)
                    runs.append(
                        manual_run(
                            systems=adapter,
                            size=size,
                            created="2026-08-31T14:40:15Z",
                            run_id=run_id,
                        )
                    )
                    run_id += 1
            pr = {
                **PR_NEW,
                "number": 117033,
                "merged_at": "2026-08-31T14:54:15Z",
            }
            client = FakeGitHub(
                [pr],
                contains_map(new_has=[MERGE_NEW]),
                runs=runs,
            )
            plan = planner.plan_pairs(
                root=root,
                sizes=list(sizes),
                current_git_hash=NEW,
                client=client,
                now=NOW,
            )
            self.assertEqual(len(plan["pairs"]), 3)
            self.assertEqual(plan["skipped"], [])
            self.assertTrue(
                all(pair["reason"] == "bootstrap" for pair in plan["pairs"])
            )
            self.assertTrue(
                all(pair["prs"][0]["number"] == 117033 for pair in plan["pairs"])
            )

    def test_current_pair_skips_before_loading_benchmark_runs(self):
        with tempfile.TemporaryDirectory() as root:
            for adapter in planner.ADAPTERS:
                write_result(root, adapter, "S", "20260831", "m7g-xlarge", NEW)
            client = FakeGitHub(
                [PR_NEW],
                contains_map(new_has=[MERGE_NEW]),
                runs=[manual_run(status="in_progress")],
            )
            plan = planner.plan_pairs(
                root=root,
                sizes=["S"],
                current_git_hash=NEW,
                client=client,
                now=NOW,
            )
            self.assertEqual(plan["pairs"], [])
            self.assertEqual(
                [pair["reason"] for pair in plan["skipped"]],
                ["same_git_hash"],
            )
            self.assertEqual(client.run_calls, 0)

    def test_stale_pair_dispatches_once_the_run_ages_out(self):
        with tempfile.TemporaryDirectory() as root:
            for adapter in planner.ADAPTERS:
                write_result(root, adapter, "S", "20260831", "m7g-xlarge", None)
            runs = [manual_run(created="2026-08-20T00:00:00Z")]
            client = FakeGitHub([PR_NEW], contains_map(new_has=[MERGE_NEW]), runs=runs)
            plan = planner.plan_pairs(
                root=root,
                sizes=["S"],
                current_git_hash=NEW,
                client=client,
                now=NOW,
                inflight_window_hours=1,
            )
            self.assertEqual(len(plan["pairs"]), 1)
            self.assertTrue(all(p["reason"] == "bootstrap" for p in plan["pairs"]))

    def test_live_run_suppresses_an_off_master_dispatch(self):
        with tempfile.TemporaryDirectory() as root:
            write_result(root, "clickhouse", "S", "20260831", "m7g-xlarge", OLD)
            write_result(root, "clickhouse", "M", "20260831", "m7g-2xlarge", OLD)
            runs = [manual_run(status="in_progress")]
            client = FakeGitHub(
                [PR_NEW],
                contains_map(new_has=[MERGE_NEW]),
                related=False,
                runs=runs,
            )
            plan = planner.plan_pairs(
                root=root,
                sizes=["S", "M"],
                current_git_hash=NEW,
                client=client,
                now=NOW,
            )
            held = [p for p in plan["skipped"] if p["reason"] == "in_flight"]
            self.assertEqual(len(held), 1)
            self.assertEqual(held[0]["size"], "S")
            self.assertEqual(
                [(p["systems"], p["size"]) for p in plan["pairs"]],
                [("clickhouse", "M")],
            )
            self.assertTrue(all(p["reason"] == "off_master" for p in plan["pairs"]))

    def test_off_master_dispatches_when_no_run_covers_it(self):
        with tempfile.TemporaryDirectory() as root:
            for adapter in planner.ADAPTERS:
                write_result(root, adapter, "S", "20260831", "m7g-xlarge", OLD)
            runs = [manual_run(size="M", status="in_progress")]
            client = FakeGitHub(
                [PR_NEW],
                contains_map(new_has=[MERGE_NEW]),
                related=False,
                runs=runs,
            )
            plan = planner.plan_pairs(
                root=root,
                sizes=["S"],
                current_git_hash=NEW,
                client=client,
                now=NOW,
            )
            self.assertEqual(len(plan["pairs"]), 1)
            self.assertTrue(all(p["reason"] == "off_master" for p in plan["pairs"]))

    def test_guard_can_be_disabled(self):
        with tempfile.TemporaryDirectory() as root:
            for adapter in planner.ADAPTERS:
                write_result(root, adapter, "S", "20260831", "m7g-xlarge", None)
            runs = [manual_run(status="in_progress")]
            client = FakeGitHub([PR_NEW], contains_map(new_has=[MERGE_NEW]), runs=runs)
            plan = planner.plan_pairs(
                root=root,
                sizes=["S"],
                current_git_hash=NEW,
                client=client,
                now=NOW,
                inflight_guard=False,
            )
            self.assertEqual(len(plan["pairs"]), 1)
            self.assertEqual(client.run_calls, 0)

    def test_force_dispatches_same_git_hash(self):
        with tempfile.TemporaryDirectory() as root:
            for adapter in planner.ADAPTERS:
                write_result(root, adapter, "S", "20260831", "m7g-xlarge", NEW)
            client = FakeGitHub([PR_NEW], contains_map(new_has=[MERGE_NEW]))
            plan = planner.plan_pairs(
                root=root,
                sizes=["S"],
                current_git_hash=NEW,
                client=client,
                now=NOW,
                force=True,
            )
            self.assertEqual(len(plan["pairs"]), 1)
            self.assertTrue(all(p["reason"] == "forced" for p in plan["pairs"]))
            self.assertEqual(plan["skipped"], [])
            self.assertEqual(client.run_calls, 0)

    def test_force_dispatches_current_pair(self):
        with tempfile.TemporaryDirectory() as root:
            write_result(
                root, "clickhouse", "S", "20260828", "m7g-xlarge", OLD
            )
            client = FakeGitHub(
                [PR_OLD],
                contains_map(new_has=[MERGE_OLD], old_has=[MERGE_OLD]),
            )
            plan = planner.plan_pairs(
                root=root,
                sizes=["S"],
                current_git_hash=NEW,
                client=client,
                now=NOW,
                force=True,
            )
            self.assertEqual(len(plan["pairs"]), 1)
            self.assertTrue(all(p["reason"] == "forced" for p in plan["pairs"]))
            self.assertEqual(plan["skipped"], [])

    def test_force_still_targets_newer_master(self):
        with tempfile.TemporaryDirectory() as root:
            write_result(
                root, "clickhouse", "S", "20260828", "m7g-xlarge", OLD
            )
            client = FakeGitHub(
                [PR_NEW],
                contains_map(new_has=[MERGE_NEW]),
            )
            plan = planner.plan_pairs(
                root=root,
                sizes=["S"],
                current_git_hash=NEW,
                client=client,
                now=NOW,
                force=True,
            )
            self.assertEqual(len(plan["pairs"]), 1)
            self.assertTrue(all(p["reason"] == "stale" for p in plan["pairs"]))
            self.assertEqual(plan["current_git_hash"], NEW)
            self.assertTrue(
                all(p["prs"][0]["merge_commit"] == MERGE_NEW for p in plan["pairs"])
            )

    def test_force_dispatches_despite_inflight(self):
        with tempfile.TemporaryDirectory() as root:
            for adapter in planner.ADAPTERS:
                write_result(root, adapter, "S", "20260831", "m7g-xlarge", None)
            runs = [manual_run(status="in_progress")]
            client = FakeGitHub([PR_NEW], contains_map(new_has=[MERGE_NEW]), runs=runs)
            plan = planner.plan_pairs(
                root=root,
                sizes=["S"],
                current_git_hash=NEW,
                client=client,
                now=NOW,
                force=True,
            )
            self.assertEqual(len(plan["pairs"]), 1)
            self.assertTrue(all(p["reason"] == "bootstrap" for p in plan["pairs"]))
            self.assertEqual(client.run_calls, 0)
            self.assertEqual(plan["skipped"], [])

    def test_parse_args_records_force(self):
        args = planner.parse_args(
            ["--size", "ALL", "--current-git-hash", NEW, "--force"]
        )
        self.assertTrue(args.force)
        args_default = planner.parse_args(
            ["--size", "S", "--current-git-hash", NEW]
        )
        self.assertFalse(args_default.force)

    def test_other_size_run_does_not_block(self):
        with tempfile.TemporaryDirectory() as root:
            for adapter in planner.ADAPTERS:
                write_result(root, adapter, "S", "20260831", "m7g-xlarge", None)
            runs = [manual_run(size="M", status="in_progress")]
            client = FakeGitHub([PR_NEW], contains_map(new_has=[MERGE_NEW]), runs=runs)
            plan = planner.plan_pairs(
                root=root,
                sizes=["S"],
                current_git_hash=NEW,
                client=client,
                now=NOW,
            )
            self.assertEqual(len(plan["pairs"]), 1)

    def test_summary_reports_the_covering_run(self):
        plan = {
            "current_git_hash": NEW,
            "pairs": [],
            "skipped": [
                {
                    "size": "S",
                    "systems": "clickhouse",
                    "reason": "in_flight",
                    "previous_git_hash": None,
                    "in_flight_run": manual_run(status="in_progress"),
                }
            ],
            "bootstrap": [],
        }
        summary = planner.render_summary(plan)
        self.assertIn("in_flight", summary)
        self.assertIn("actions/runs/33442739145", summary)


if __name__ == "__main__":
    unittest.main()
