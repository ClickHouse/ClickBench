#!/usr/bin/env python3
"""Plan non-ClickHouse adapter reruns when a newer stable release exists.

A pair is stale when the latest upstream version is greater than the
newest complete board result's product version. The pin in benchmark.sh
is never downgraded: the dispatched env uses max(pin, latest).

The target is the highest stable release of the repository, not whatever
GitHub reports as `releases/latest`. That endpoint answers with the most
recent release across every maintenance line, so it returns 9.4.6 for
elastic/elasticsearch while 9.5.2 is current.

Thanos also compares the ingest Prometheus version from `topology.ingest`.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from datetime import datetime, timezone
from typing import Any, Callable

_TOOLS_DIR = os.path.dirname(os.path.realpath(__file__))
_ROOT_DIR = os.path.dirname(_TOOLS_DIR)
sys.path.insert(0, _ROOT_DIR)
from lib.adapter_versions import (  # noqa: E402
    ADAPTER_ORDER,
    ADAPTERS,
    TECHNOLOGIES,
    TECHNOLOGY_ORDER,
    DiscoverError,
    board_versions,
    format_adapter_versions,
    max_version,
    parse_ingest_prometheus,
    parse_pin,
    select_highest_stable,
    strip_result_prefix,
    version_gt,
)
from lib.scale_size import load_size_config  # noqa: E402

_CHPLAN_PATH = os.path.join(_TOOLS_DIR, "plan-comp-promql-benchmarks.py")
_chplan_spec = importlib.util.spec_from_file_location(
    "plan_comp_promql_benchmarks", _CHPLAN_PATH
)
chplan = importlib.util.module_from_spec(_chplan_spec)
assert _chplan_spec.loader is not None
_chplan_spec.loader.exec_module(chplan)

RELEASES_PER_PAGE = 100


def discover_github_version(
    *,
    repo: str,
    tag_prefix: str,
    client: chplan.GitHubClient | None = None,
    github_releases: Callable[[str], Any] | None = None,
) -> str:
    if github_releases is not None:
        releases = github_releases(repo)
    else:
        if client is None:
            raise DiscoverError("GitHub client is required for release discovery")
        releases = client._get(
            f"https://api.github.com/repos/{repo}/releases?per_page={RELEASES_PER_PAGE}"
        )
    if not isinstance(releases, list):
        raise DiscoverError(f"unexpected releases payload for {repo}")
    return select_highest_stable(releases, tag_prefix=tag_prefix, repo=repo)


def discover_knob(
    knob: dict[str, Any],
    *,
    client: chplan.GitHubClient | None = None,
    github_releases: Callable[[str], Any] | None = None,
) -> str:
    source = knob["source"]
    if source == "github":
        return discover_github_version(
            repo=knob["repo"],
            tag_prefix=knob.get("tag_prefix") or "",
            client=client,
            github_releases=github_releases,
        )
    raise DiscoverError(f"unknown release source {source!r}")


def selected_adapters(adapter_arg: str) -> tuple[str, ...]:
    value = str(adapter_arg).strip()
    if value in ("", "ALL"):
        return ADAPTER_ORDER
    adapters = TECHNOLOGIES.get(value)
    if adapters is None:
        raise ValueError(
            "product must be one of "
            + ", ".join(TECHNOLOGY_ORDER)
            + f" or ALL, got {adapter_arg!r}"
        )
    return adapters


def pair_is_stale(board: dict[str, str | None], target: dict[str, str]) -> bool:
    for env, want in target.items():
        have = board.get(env)
        if have is None:
            return True
        if version_gt(want, have):
            return True
    return False


def plan_pairs(
    *,
    root: str,
    sizes: list[str],
    client: chplan.GitHubClient,
    inflight_guard: bool = True,
    inflight_window_hours: float | None = None,
    now: datetime | None = None,
    github_releases: Callable[[str], Any] | None = None,
    adapters: tuple[str, ...] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    names = adapters or ADAPTER_ORDER
    latest_cache: dict[tuple[str, str], str] = {}
    runs: list[dict[str, Any]] | None = None
    moment = now or datetime.now(timezone.utc)
    pairs: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    bootstrap: list[dict[str, Any]] = []
    guard_inflight = inflight_guard and not force

    def latest_for(knob: dict[str, Any]) -> str:
        cache_key = (knob["source"], knob.get("repo") or knob["env"])
        if cache_key not in latest_cache:
            latest_cache[cache_key] = discover_knob(
                knob,
                client=client,
                github_releases=github_releases,
            )
        return latest_cache[cache_key]

    for size in sizes:
        machine = load_size_config(size)["machine"]
        window_s = chplan.inflight_window_s(size, inflight_window_hours)
        for adapter in names:
            path, data = chplan.newest_complete_result(root, adapter, size, machine)
            pins: dict[str, str] = {}
            latest: dict[str, str] = {}
            target: dict[str, str] = {}
            for knob in ADAPTERS[adapter]["knobs"]:
                env = knob["env"]
                pin = parse_pin(root, adapter, env)
                if not pin:
                    raise DiscoverError(f"{adapter} is missing pin {env}")
                found = latest_for(knob)
                pins[env] = pin
                latest[env] = found
                target[env] = max_version(pin, found)
            board = board_versions(adapter, data)
            record: dict[str, Any] = {
                "size": size,
                "systems": adapter,
                "machine": machine,
                "result_path": path,
                "pinned": pins,
                "latest": latest,
                "target": target,
                "board": board,
                "adapter_versions": format_adapter_versions(target),
            }
            missing_board = any(board.get(env) is None for env in target)
            if not pair_is_stale(board, target):
                if force:
                    record["reason"] = "forced"
                    pairs.append(record)
                    continue
                record["reason"] = "current"
                skipped.append(record)
                continue
            if missing_board:
                record["reason"] = "bootstrap"
            elif any(version_gt(latest[env], pins[env]) for env in target):
                record["reason"] = "stale"
            else:
                # Pin is already at latest, but the board is behind the pin.
                record["reason"] = "stale"

            if guard_inflight:
                if runs is None:
                    runs = client.list_benchmark_runs()
                held = chplan.covering_run(
                    runs,
                    size=size,
                    adapter=adapter,
                    now=moment,
                    window_s=window_s,
                    not_before=None,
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
        "pairs": pairs,
        "skipped": skipped,
        "bootstrap": bootstrap,
        "latest": {f"{source}:{repo}": ver for (source, repo), ver in sorted(latest_cache.items())},
    }


def render_summary(plan: dict[str, Any]) -> str:
    lines = [
        "## Adapter version scheduler",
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
            lines.append(f"  Versions: `{pair['adapter_versions']}`")
            board = pair.get("board") or {}
            for env, want in (pair.get("target") or {}).items():
                have = board.get(env) or "missing"
                lines.append(f"  - `{env}` board `{have}` -> `{want}`")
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
    parser.add_argument(
        "--adapter",
        default="ALL",
        help="prometheus, thanos, victoriametrics, mimir, cortex, elasticsearch, or ALL",
    )
    parser.add_argument(
        "--bench-repo",
        default=os.environ.get("GITHUB_REPOSITORY") or chplan.DEFAULT_BENCH_REPO,
    )
    parser.add_argument(
        "--inflight-window-hours",
        type=float,
        default=None,
    )
    parser.add_argument("--no-inflight-guard", action="store_true")
    parser.add_argument(
        "--force",
        action="store_true",
        help=(
            "Dispatch every selected pair even when the board is current "
            "or a matching benchmark-manual run is already in flight. "
            "Still targets max(pin, latest stable)."
        ),
    )
    parser.add_argument("--out", default="")
    parser.add_argument("--summary-md", default="")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        sizes = chplan.selected_sizes(args.size)
        adapters = selected_adapters(args.adapter)
        client = chplan.GitHubClient(bench_repo=args.bench_repo)
        plan = plan_pairs(
            root=os.path.abspath(args.root),
            sizes=sizes,
            client=client,
            inflight_guard=not args.no_inflight_guard,
            inflight_window_hours=args.inflight_window_hours,
            adapters=adapters,
            force=args.force,
        )
    except (chplan.GitHubError, DiscoverError, ValueError, OSError) as error:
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
