#!/usr/bin/env python3
"""Plan ClickHouse adapter reruns for merged label:comp-promql pull requests.

A pair is stale when a merged ClickHouse/ClickHouse pull request with
label:comp-promql has a merge commit that is an ancestor of the current
master binary git hash and is not an ancestor of that pair's last
checked-in git_hash.

Existing result files with a missing git_hash are bootstrap-stale.

A pair whose git_hash is not an ancestor of the current master binary was
not measured on master, so no commit range explains it. That pair reruns
on the current binary and the rerun replaces the board entry. One such
entry degrades its own pair only; the other pairs still plan. A GitHub
failure is a different case and still aborts the whole plan.

A stale pair is not dispatched while a benchmark-manual run already covers
it. Such a run holds a machine whose result has not reached the board yet.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
from lib import github_compare  # noqa: E402
from lib.github_compare import (  # noqa: E402
    ANCESTOR_STATUSES,
    GitHubError,
    GitHubNotFound,
    compare_url,
    get_json,
)
from lib.scale_size import SIZE_ORDER, load_size_config, require_single_host  # noqa: E402

ADAPTERS = ("clickhouse",)
SINGLE_HOST_SIZES = SIZE_ORDER
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
DEFAULT_CH_REPO = "ClickHouse/ClickHouse"
DEFAULT_BENCH_REPO = "ClickHouse/ClickBench"
BENCHMARK_WORKFLOW = "timeseries-benchmark-manual.yml"
DEFAULT_SEARCH_WINDOW_DAYS = 90
DEFAULT_SEARCH_LIMIT = 100
DEFAULT_RUN_LIMIT = 100
# The collector runs hourly, so a result reaches the board about an hour
# after the machine shuts down.
COLLECTION_ALLOWANCE_S = 3600
RUN_TITLE_RE = re.compile(r"^Benchmark\s+(?P<systems>.+?)\s+\(size\s+(?P<size>[^)]+)\)")
DEFAULT_LEAGUE_TITLE = "the default league"
ACTIVE_RUN_STATUSES = frozenset(
    {"queued", "in_progress", "waiting", "requested", "pending", "action_required"}
)


class NotAnAncestor(GitHubError):
    """A recorded git hash is not an ancestor of the current master binary.

    The board entry was measured with a binary that is not on master, so
    the range of commits between the two is not defined.
    """


def normalize_git_hash(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if SHA_RE.fullmatch(text):
        return text
    return None


def is_complete_result(data: Any, adapter: str) -> bool:
    if not isinstance(data, dict):
        return False
    if data.get("backend") != adapter:
        return False
    queries = data.get("queries")
    return isinstance(queries, list) and len(queries) > 0


def newest_complete_result(
    root: str, adapter: str, size: str, machine: str
) -> tuple[str | None, dict | None]:
    results_dir = os.path.join(root, adapter, "results", size)
    if not os.path.isdir(results_dir):
        return None, None
    newest_path = None
    newest_date = ""
    newest_data = None
    for run_date in os.listdir(results_dir):
        if not re.fullmatch(r"\d{8}", run_date):
            continue
        path = os.path.join(results_dir, run_date, f"{machine}.json")
        if not os.path.isfile(path):
            continue
        try:
            with open(path) as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            continue
        if not is_complete_result(data, adapter):
            continue
        if run_date >= newest_date:
            newest_date = run_date
            newest_path = path
            newest_data = data
    return newest_path, newest_data


def selected_sizes(size_arg: str) -> list[str]:
    value = str(size_arg).strip()
    if value == "ALL":
        return list(SINGLE_HOST_SIZES)
    if value not in SINGLE_HOST_SIZES:
        raise ValueError(
            f"size must be one of {', '.join(SINGLE_HOST_SIZES)} or ALL, got {size_arg!r}"
        )
    require_single_host(value)
    return [value]


class GitHubClient:
    def __init__(
        self,
        *,
        repo: str = DEFAULT_CH_REPO,
        bench_repo: str = DEFAULT_BENCH_REPO,
        token: str | None = None,
        opener: Callable[[urllib.request.Request], Any] | None = None,
    ) -> None:
        self.repo = repo
        self.bench_repo = bench_repo
        self.token = token or os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        self._opener = opener or urllib.request.urlopen

    def _get(self, url: str) -> Any:
        return get_json(
            url,
            token=self.token,
            opener=self._opener,
            user_agent="timeseries-benchmark-automatic",
        )

    def _graphql(self, query: str, variables: dict[str, Any]) -> Any:
        headers = {
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "timeseries-benchmark-automatic",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        body = json.dumps({"query": query, "variables": variables}).encode()
        request = urllib.request.Request(
            "https://api.github.com/graphql", data=body, headers=headers, method="POST"
        )
        try:
            with self._opener(request) as response:
                payload = json.loads(response.read().decode("utf-8"))
                status = getattr(response, "status", 200)
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace") if error.fp else ""
            raise GitHubError(
                f"POST https://api.github.com/graphql returned {error.code}: {detail}"
            ) from error
        except (urllib.error.URLError, json.JSONDecodeError) as error:
            raise GitHubError(f"POST https://api.github.com/graphql failed: {error}") from error
        if status >= 400:
            raise GitHubError(
                f"POST https://api.github.com/graphql returned {status}"
            )
        if not isinstance(payload, dict) or payload.get("errors"):
            raise GitHubError(f"GraphQL returned errors: {payload.get('errors')}")
        return payload.get("data")

    def compare_status(self, base: str, head: str) -> str:
        return github_compare.compare_status(
            self.repo, base, head, token=self.token, opener=self._opener
        )

    def contains_commit(self, commit: str, tip: str) -> bool:
        try:
            status = self.compare_status(commit, tip)
        except GitHubNotFound:
            return False
        return status in ANCESTOR_STATUSES

    def commits_between(self, previous: str, current: str) -> set[str]:
        url = compare_url(self.repo, previous, current, per_page=100)
        try:
            payload = self._get(url)
        except GitHubNotFound as error:
            raise NotAnAncestor(
                f"git hashes {previous} and {current} are unrelated or unknown"
            ) from error
        if not isinstance(payload, dict):
            raise GitHubError(f"compare {previous}...{current} returned no object")
        status = payload.get("status")
        # behind: the board hash is a descendant of the binary, so both are on
        # master and no commit is missing from the board.
        if status in {"identical", "behind"}:
            return set()
        if status != "ahead":
            raise NotAnAncestor(
                f"git hash {current} is not ahead of {previous} (status: {status})"
            )
        total = payload.get("total_commits")
        if not isinstance(total, int):
            raise GitHubError(f"compare {previous}...{current} returned no commit count")
        commits: set[str] = set()
        page = 1
        while True:
            rows = payload.get("commits")
            if not isinstance(rows, list):
                raise GitHubError(f"compare {previous}...{current} returned no commits")
            if not rows and len(commits) < total:
                raise GitHubError(
                    f"compare {previous}...{current} returned fewer commits than expected"
                )
            for row in rows:
                sha = normalize_git_hash(row.get("sha") if isinstance(row, dict) else None)
                if not sha:
                    raise GitHubError(
                        f"compare {previous}...{current} returned an invalid commit"
                    )
                commits.add(sha)
            if len(commits) >= total:
                return commits
            page += 1
            payload = self._get(f"{url}&page={page}")

    def list_merged_comp_promql(
        self, *, limit: int, search_window_days: int
    ) -> list[dict[str, Any]]:
        since = (
            datetime.now(timezone.utc) - timedelta(days=search_window_days)
        ).strftime("%Y-%m-%d")
        query = f"repo:{self.repo} is:pr is:merged label:comp-promql merged:>{since}"
        graphql = """
        query($query: String!, $limit: Int!) {
          search(query: $query, type: ISSUE, first: $limit) {
            nodes {
              ... on PullRequest {
                number
                title
                url
                mergedAt
                mergeCommit { oid }
                labels(first: 100) { nodes { name } }
              }
            }
          }
        }
        """
        payload = self._graphql(
            graphql,
            {"query": f"{query} sort:updated-desc", "limit": min(limit, 100)},
        )
        search = payload.get("search") if isinstance(payload, dict) else None
        rows = search.get("nodes") if isinstance(search, dict) else None
        if not isinstance(rows, list):
            raise GitHubError("GraphQL search returned no nodes")
        out: list[dict[str, Any]] = []
        for row in rows[:limit]:
            if not isinstance(row, dict):
                raise GitHubError("GraphQL search node is not an object")
            number = row.get("number")
            if not isinstance(number, int):
                continue
            if not row.get("mergedAt"):
                continue
            merge_commit = row.get("mergeCommit")
            merge = merge_commit.get("oid") if isinstance(merge_commit, dict) else None
            merge_hash = normalize_git_hash(merge)
            if not merge_hash:
                raise GitHubError(
                    f"pull request {number} has no merge commit SHA"
                )
            labels = [
                str(label.get("name") or "")
                for label in ((row.get("labels") or {}).get("nodes") or [])
                if isinstance(label, dict)
            ]
            if "comp-promql" not in labels:
                continue
            out.append(
                {
                    "number": number,
                    "title": str(row.get("title") or ""),
                    "url": str(
                        row.get("url")
                        or f"https://github.com/{self.repo}/pull/{number}"
                    ),
                    "merged_at": str(row.get("mergedAt") or ""),
                    "merge_commit": merge_hash,
                }
            )
        out.sort(key=lambda item: item.get("merged_at") or "", reverse=True)
        return out

    def list_benchmark_runs(self, *, limit: int = DEFAULT_RUN_LIMIT) -> list[dict[str, Any]]:
        url = (
            f"https://api.github.com/repos/{self.bench_repo}/actions/workflows/"
            f"{BENCHMARK_WORKFLOW}/runs?per_page={min(limit, 100)}"
        )
        payload = self._get(url)
        rows = payload.get("workflow_runs") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            raise GitHubError(f"{BENCHMARK_WORKFLOW} runs returned no workflow_runs")
        out: list[dict[str, Any]] = []
        for row in rows[:limit]:
            if not isinstance(row, dict):
                raise GitHubError(f"{BENCHMARK_WORKFLOW} run is not an object")
            out.append(
                {
                    "id": row.get("id"),
                    "title": str(row.get("display_title") or ""),
                    "status": str(row.get("status") or ""),
                    "created_at": str(row.get("created_at") or ""),
                    "url": str(row.get("html_url") or ""),
                }
            )
        return out


def first_pr_in_current(
    client: GitHubClient,
    *,
    current: str,
    candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    for candidate in candidates:
        if client.contains_commit(candidate["merge_commit"], current):
            return [candidate]
    return []


def parse_timestamp(value: str) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def run_covers_pair(title: str, *, size: str, adapter: str) -> bool:
    match = RUN_TITLE_RE.match(str(title or "").strip())
    if not match:
        return False
    if match.group("size").strip() != size:
        return False
    systems = match.group("systems").strip()
    if systems == DEFAULT_LEAGUE_TITLE:
        return True
    return adapter in {token for token in re.split(r"[\s,]+", systems) if token}


def run_holds_machine(
    run: dict[str, Any],
    *,
    now: datetime,
    window_s: int,
    not_before: datetime | None = None,
) -> bool:
    created = parse_timestamp(run.get("created_at"))
    if created is None:
        raise GitHubError(f"benchmark run {run.get('id')} has an invalid created_at")
    if not_before is not None and created < not_before:
        return False
    if str(run.get("status") or "").strip() in ACTIVE_RUN_STATUSES:
        return True
    return created >= now - timedelta(seconds=window_s)


def latest_pr_merge_time(prs: list[dict[str, Any]]) -> datetime | None:
    latest: datetime | None = None
    for pr in prs:
        merged = parse_timestamp(pr.get("merged_at"))
        if merged is None:
            raise GitHubError(
                f"pull request {pr.get('number')} has an invalid merged_at"
            )
        if latest is None or merged > latest:
            latest = merged
    return latest


def covering_run(
    runs: list[dict[str, Any]],
    *,
    size: str,
    adapter: str,
    now: datetime,
    window_s: int,
    not_before: datetime | None,
) -> dict[str, Any] | None:
    for run in runs:
        if not run_covers_pair(run.get("title", ""), size=size, adapter=adapter):
            continue
        if run_holds_machine(
            run,
            now=now,
            window_s=window_s,
            not_before=not_before,
        ):
            return run
    return None


def inflight_window_s(size: str, override_hours: float | None = None) -> int:
    if override_hours is not None:
        return int(float(override_hours) * 3600)
    timeout_s = load_size_config(size).get("timeout_s")
    return int(timeout_s) + COLLECTION_ALLOWANCE_S


def plan_pairs(
    *,
    root: str,
    sizes: list[str],
    current_git_hash: str,
    client: GitHubClient,
    search_window_days: int = DEFAULT_SEARCH_WINDOW_DAYS,
    search_limit: int = DEFAULT_SEARCH_LIMIT,
    inflight_guard: bool = True,
    inflight_window_hours: float | None = None,
    now: datetime | None = None,
    force: bool = False,
) -> dict[str, Any]:
    current = normalize_git_hash(current_git_hash)
    if not current:
        raise GitHubError(
            f"current git hash is invalid: {current_git_hash!r}"
        )
    candidates = client.list_merged_comp_promql(
        limit=search_limit, search_window_days=search_window_days
    )
    runs: list[dict[str, Any]] | None = None
    moment = now or datetime.now(timezone.utc)
    pairs: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    bootstrap: list[dict[str, Any]] = []
    bootstrap_prs: list[dict[str, Any]] | None = None
    # None marks a previous hash that is not an ancestor of the current
    # master binary, so every pair holding it is off master.
    commits_by_previous: dict[str, set[str] | None] = {}
    guard_inflight = inflight_guard and not force
    for size in sizes:
        machine = load_size_config(size)["machine"]
        window_s = inflight_window_s(size, inflight_window_hours)
        for adapter in ADAPTERS:
            path, data = newest_complete_result(root, adapter, size, machine)
            previous = normalize_git_hash((data or {}).get("git_hash")) if data else None
            record = {
                "size": size,
                "systems": adapter,
                "machine": machine,
                "result_path": path,
                "previous_git_hash": previous,
            }
            if previous is None:
                if bootstrap_prs is None:
                    bootstrap_prs = first_pr_in_current(
                        client, current=current, candidates=candidates
                    )
                record["reason"] = "bootstrap"
                record["prs"] = bootstrap_prs
            elif previous == current:
                if force:
                    record["reason"] = "forced"
                    record["prs"] = []
                    pairs.append(record)
                    continue
                record["reason"] = "same_git_hash"
                record["prs"] = []
                skipped.append(record)
                continue
            else:
                if previous not in commits_by_previous:
                    try:
                        commits_by_previous[previous] = client.commits_between(
                            previous, current
                        )
                    except NotAnAncestor:
                        commits_by_previous[previous] = None
                new_commits = commits_by_previous[previous]
                if new_commits is None:
                    # No commit range explains a board hash that is off
                    # master, so the pull request list stays empty and a
                    # fresh master run replaces the entry.
                    record["reason"] = "off_master"
                    record["prs"] = []
                else:
                    prs = [pr for pr in candidates if pr["merge_commit"] in new_commits]
                    if not prs:
                        if force:
                            record["reason"] = "forced"
                            record["prs"] = []
                            pairs.append(record)
                            continue
                        record["reason"] = "current"
                        record["prs"] = []
                        skipped.append(record)
                        continue
                    record["reason"] = "stale"
                    record["prs"] = prs

            missing_prs = record["prs"]
            if guard_inflight and (missing_prs or record["reason"] == "off_master"):
                not_before = latest_pr_merge_time(missing_prs)
                if runs is None:
                    runs = client.list_benchmark_runs()
                held = covering_run(
                    runs,
                    size=size,
                    adapter=adapter,
                    now=moment,
                    window_s=window_s,
                    not_before=not_before,
                )
                if held is not None:
                    record["reason"] = "in_flight"
                    record["in_flight_run"] = held
                    skipped.append(record)
                    continue

            pairs.append(record)
            if record["reason"] == "bootstrap":
                bootstrap.append(record)
    return {
        "current_git_hash": current,
        "pairs": pairs,
        "skipped": skipped,
        "bootstrap": bootstrap,
    }


def render_summary(plan: dict[str, Any]) -> str:
    lines = [
        "## Comp-PromQL scheduler",
        "",
        f"Current master git hash: `{plan['current_git_hash']}`",
        "",
    ]
    pairs = plan.get("pairs") or []
    if not pairs:
        lines.append("No stale pairs. No benchmark-manual runs will be dispatched.")
    else:
        lines.append(f"Dispatch {len(pairs)} stale pair(s):")
        lines.append("")
        for pair in pairs:
            lines.append(
                f"- `{pair['size']}` `{pair['systems']}` ({pair['reason']})"
            )
            previous = pair.get("previous_git_hash")
            if previous:
                lines.append(f"  Previous git hash: `{previous}`")
            else:
                lines.append("  Previous git hash: missing (bootstrap)")
            prs = pair.get("prs") or []
            if pair.get("reason") == "off_master":
                lines.append(
                    "  This git hash is not an ancestor of the current master "
                    "binary, so the entry was not measured on master."
                )
            elif not prs:
                lines.append("  No merged `comp-promql` pull requests listed for this pair.")
            for pr in prs:
                lines.append(
                    f"  - [{pr['title']}]({pr['url']})"
                )
        lines.append("")
        if any(pair.get("reason") == "off_master" for pair in pairs):
            lines.append(
                "An `off_master` pair reruns on the current master binary. "
                "The rerun replaces the board entry."
            )
            lines.append("")
        if any(pair.get("reason") == "forced" for pair in pairs):
            lines.append(
                "Force is on: current board pairs and in-flight runs still dispatch."
            )
            lines.append("")
    skipped = plan.get("skipped") or []
    if skipped:
        lines.append("Skipped pairs:")
        lines.append("")
        for pair in skipped:
            lines.append(
                f"- `{pair['size']}` `{pair['systems']}` ({pair['reason']})"
            )
            if pair.get("previous_git_hash"):
                lines.append(f"  Previous git hash: `{pair['previous_git_hash']}`")
            held = pair.get("in_flight_run")
            if held:
                url = held.get("url") or ""
                status = held.get("status") or ""
                created = held.get("created_at") or ""
                lines.append(
                    f"  A benchmark run already covers this pair: {url} "
                    f"(status {status}, created {created})"
                )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--size", required=True, help="S, M, L, XL, XXL, or ALL")
    parser.add_argument("--current-git-hash", required=True)
    parser.add_argument("--ch-repo", default=DEFAULT_CH_REPO)
    parser.add_argument(
        "--bench-repo",
        default=os.environ.get("GITHUB_REPOSITORY") or DEFAULT_BENCH_REPO,
        help="Repository whose benchmark-manual runs guard against duplicates",
    )
    parser.add_argument("--search-window-days", type=int, default=DEFAULT_SEARCH_WINDOW_DAYS)
    parser.add_argument("--limit", type=int, default=DEFAULT_SEARCH_LIMIT)
    parser.add_argument(
        "--inflight-window-hours",
        type=float,
        default=None,
        help="Override the window a finished launch still holds a machine for",
    )
    parser.add_argument(
        "--no-inflight-guard",
        action="store_true",
        help="Dispatch stale pairs even when a benchmark run already covers them",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help=(
            "Dispatch every selected pair even when the board already matches "
            "the current master hash or a matching benchmark-manual run is "
            "already in flight. Still plans against the inspected current GIT_HASH."
        ),
    )
    parser.add_argument("--out", default="")
    parser.add_argument("--summary-md", default="")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        sizes = selected_sizes(args.size)
        client = GitHubClient(repo=args.ch_repo, bench_repo=args.bench_repo)
        plan = plan_pairs(
            root=os.path.abspath(args.root),
            sizes=sizes,
            current_git_hash=args.current_git_hash,
            client=client,
            search_window_days=args.search_window_days,
            search_limit=args.limit,
            inflight_guard=not args.no_inflight_guard,
            inflight_window_hours=args.inflight_window_hours,
            force=args.force,
        )
    except (GitHubError, ValueError, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    encoded = json.dumps(plan, indent=2, sort_keys=True)
    if args.out:
        with open(args.out, "w") as handle:
            handle.write(encoded)
            handle.write("\n")
    else:
        print(encoded)
    summary = render_summary(plan)
    if args.summary_md:
        with open(args.summary_md, "w") as handle:
            handle.write(summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as handle:
            handle.write(summary)
            if not summary.endswith("\n"):
                handle.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
