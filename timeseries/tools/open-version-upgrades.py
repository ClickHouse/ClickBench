#!/usr/bin/env python3
"""Open a pull request for every product with a newer stable release.

Run weekly by .github/workflows/timeseries-version-upgrades.yml. A system pins
its release in benchmark.sh as a shell default, ${BENCH_*_VERSION:-1.2.3}. For
each product this script compares the pins with the highest stable release on
GitHub and, if one is behind, opens a pull request that raises them. The pull
request is then benchmarked and gets its results like any other one.

A product is left alone while a pull request that edits one of its pin files is
open: Prometheus and Thanos share thanos/benchmark.sh, and two upgrades at once
would write the same result files. A release whose pull request was closed
without merging is not proposed again.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]  # timeseries/
BRANCH_PREFIX = "auto-upgrade/timeseries-"
BOT = ("github-actions[bot]", "41898282+github-actions[bot]@users.noreply.github.com")

# Pins are (file, variable). The order matters where products share a file: the
# first one with a new release goes first.
PRODUCTS: dict[str, dict[str, Any]] = {
    "prometheus": {
        "title": "Prometheus",
        "repo": "prometheus/prometheus",
        "tag_prefix": "v",
        "pins": [
            ("prometheus/benchmark.sh", "BENCH_PROM_VERSION"),
            ("thanos/benchmark.sh", "BENCH_THANOS_PROM_VERSION"),
        ],
    },
    "thanos": {
        "title": "Thanos",
        "repo": "thanos-io/thanos",
        "tag_prefix": "v",
        "pins": [("thanos/benchmark.sh", "BENCH_THANOS_VERSION")],
    },
    "victoriametrics": {
        "title": "VictoriaMetrics",
        "repo": "VictoriaMetrics/VictoriaMetrics",
        "tag_prefix": "v",
        "pins": [
            ("victoriametrics-single/benchmark.sh", "BENCH_VM_VERSION"),
            ("victoriametrics-cluster/benchmark.sh", "BENCH_VM_VERSION"),
        ],
    },
    "mimir": {
        "title": "Mimir",
        "repo": "grafana/mimir",
        "tag_prefix": "mimir-",
        "pins": [("mimir/benchmark.sh", "BENCH_MIMIR_VERSION")],
    },
    "cortex": {
        "title": "Cortex",
        "repo": "cortexproject/cortex",
        "tag_prefix": "v",
        "pins": [("cortex/benchmark.sh", "BENCH_CORTEX_VERSION")],
    },
    "elasticsearch": {
        "title": "Elasticsearch",
        "repo": "elastic/elasticsearch",
        "tag_prefix": "v",
        "pins": [("elasticsearch/benchmark.sh", "BENCH_ES_VERSION")],
    },
}

# A version goes into a shell script, so only a plain release number is taken.
# This also drops the prereleases that GitHub does not flag (3.2.0-rc.0).
VERSION_RE = re.compile(r"[0-9]+(\.[0-9]+)+")


class UpgradeError(RuntimeError):
    pass


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def highest_stable(releases: Any, tag_prefix: str) -> str:
    """The highest stable version, not the most recent one: a project that
    maintains several lines can publish 9.5.9 after 9.6.0."""
    versions = []
    for release in releases if isinstance(releases, list) else []:
        if release.get("draft") or release.get("prerelease"):
            continue
        tag = release.get("tag_name") or ""
        version = tag[len(tag_prefix):]
        if tag.startswith(tag_prefix) and VERSION_RE.fullmatch(version):
            versions.append(version)
    if not versions:
        raise UpgradeError("no stable release found")
    return max(versions, key=version_key)


def pin_re(env: str) -> re.Pattern[str]:
    return re.compile(r"\$\{" + re.escape(env) + r":-([^}]*)\}")


def read_pin(text: str, env: str) -> str:
    match = pin_re(env).search(text)
    if not match or not VERSION_RE.fullmatch(match.group(1)):
        raise UpgradeError(f"no version pin {env}")
    return match.group(1)


def raise_pin(text: str, env: str, version: str) -> str:
    """Raise the default of env, and the copy of it in the header comment.
    A pin is never lowered."""
    old = read_pin(text, env)
    if version_key(version) <= version_key(old):
        return text
    text = pin_re(env).sub(f"${{{env}:-{version}}}", text)
    literal = re.compile(rf"(?<![0-9A-Za-z.]){re.escape(old)}(?![0-9A-Za-z.])")
    return "\n".join(
        literal.sub(version, line) if line.startswith("#") and env in line else line
        for line in text.split("\n")
    )


def run(*cmd: str, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
    if result.returncode:
        raise UpgradeError(f"{' '.join(cmd[:3])} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def fetch_releases(repo: str) -> Any:
    # The token of the workflow: an organization can refuse the robot's one.
    env = dict(os.environ)
    if env.get("RELEASES_TOKEN"):
        env["GH_TOKEN"] = env["RELEASES_TOKEN"]
    return json.loads(run("gh", "api", f"repos/{repo}/releases?per_page=100", env=env))


def pull_requests(product: str, state: str) -> list[dict[str, Any]]:
    """The pull requests of this repository from the branch of the product."""
    found = json.loads(run(
        "gh", "pr", "list", "--head", BRANCH_PREFIX + product, "--state", state,
        "--limit", "100", "--json", "url,title,state,isCrossRepository",
    ))
    return [pr for pr in found if not pr["isCrossRepository"]]


def pin_files(product: str) -> set[str]:
    return {path for path, _ in PRODUCTS[product]["pins"]}


def open_pull_request(product: str, version: str, title: str, texts: dict[str, str]) -> str:
    spec = PRODUCTS[product]
    branch = BRANCH_PREFIX + product
    release = f"https://github.com/{spec['repo']}/releases/tag/{spec['tag_prefix']}{version}"
    pins = "\n".join(f"- `{env}` in `timeseries/{path}`" for path, env in spec["pins"])
    body = f"""Raise the pinned version to [{version}]({release}):

{pins}

After an approval, `benchmark-pr.yml` runs the changed systems on every size from S to XXL, one machine per system and size. `timeseries-collect-results.yml` commits each result here when it arrives and comments on the runs that fail.

Nothing retries a missing size after the merge, so merge when all the results are in or the gap is accepted.

Opened by `timeseries/tools/open-version-upgrades.py`."""
    start = run("git", "rev-parse", "HEAD")
    try:
        for path, text in texts.items():
            (ROOT / path).write_text(text)
        run("git", "add", "--", *texts)
        run("git", "-c", f"user.name={BOT[0]}", "-c", f"user.email={BOT[1]}",
            "commit", "-q", "-m", title)
        # Force: a merged or closed pull request may have left the branch.
        run("git", "push", "-q", "-f", "origin", f"HEAD:refs/heads/{branch}")
        return run("gh", "pr", "create", "--head", branch, "--base", "main",
                   "--title", title, "--body", body)
    finally:
        run("git", "reset", "-q", "--hard", start)


def upgrade(product: str, busy: dict[str, str], dry_run: bool) -> str:
    """Open the pull request of one product if it needs one. busy maps the pin
    files of the open upgrades to their pull requests."""
    spec = PRODUCTS[product]
    version = highest_stable(fetch_releases(spec["repo"]), spec["tag_prefix"])
    texts: dict[str, str] = {}
    changed = False
    for path, env in spec["pins"]:
        old = texts.get(path) or (ROOT / path).read_text()
        texts[path] = raise_pin(old, env, version)
        changed |= texts[path] != old
    if not changed:
        return f"{version} is current"
    for path in sorted(pin_files(product)):
        if path in busy:
            return f"{version} waits for {busy[path]}"
    title = f"timeseries: {spec['title']} {version}"
    for pr in pull_requests(product, "closed"):  # includes the merged ones
        if pr["title"] == title and pr["state"] == "CLOSED":
            return f"{version} was rejected in {pr['url']}"
    url = "a new pull request (dry run)" if dry_run else open_pull_request(product, version, title, texts)
    busy.update(dict.fromkeys(pin_files(product), url))
    return f"{version} proposed in {url}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--product", default="ALL", choices=["ALL", *PRODUCTS])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    busy: dict[str, str] = {}
    for product in PRODUCTS:
        for pr in pull_requests(product, "open"):
            busy.update(dict.fromkeys(pin_files(product), pr["url"]))

    failed = False
    lines = []
    for product in PRODUCTS if args.product == "ALL" else [args.product]:
        try:
            outcome = upgrade(product, busy, args.dry_run)
        except UpgradeError as error:
            failed = True
            outcome = f"ERROR: {error}"
        lines.append(f"- {product}: {outcome}")
        print(lines[-1], flush=True)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
            summary.write("\n".join(lines) + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
