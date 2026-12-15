"""Adapter release knobs shared by the version scheduler and the collector.

Each non-ClickHouse adapter pins its product release in benchmark.sh as a
shell default, so an exported BENCH_*_VERSION overrides it. This module
holds that table, the version comparison helpers, and the pin reader and
writer that both tools/plan-adapter-version-benchmarks.py and
tools/bump-adapter-pins.py use.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

ADAPTERS: dict[str, dict[str, Any]] = {
    "prometheus": {
        "pin_file": "prometheus/benchmark.sh",
        "knobs": [
            {
                "env": "BENCH_PROM_VERSION",
                "source": "github",
                "repo": "prometheus/prometheus",
                "tag_prefix": "v",
                "result_prefix": "prometheus-",
                "role": "server",
            }
        ],
    },
    "mimir": {
        "pin_file": "mimir/benchmark.sh",
        "knobs": [
            {
                "env": "BENCH_MIMIR_VERSION",
                "source": "github",
                "repo": "grafana/mimir",
                "tag_prefix": "mimir-",
                "result_prefix": "mimir-",
                "role": "server",
            }
        ],
    },
    "cortex": {
        "pin_file": "cortex/benchmark.sh",
        "knobs": [
            {
                "env": "BENCH_CORTEX_VERSION",
                "source": "github",
                "repo": "cortexproject/cortex",
                "tag_prefix": "v",
                "result_prefix": "cortex-",
                "role": "server",
            }
        ],
    },
    "victoriametrics-single": {
        "pin_file": "victoriametrics-single/benchmark.sh",
        "knobs": [
            {
                "env": "BENCH_VM_VERSION",
                "source": "github",
                "repo": "VictoriaMetrics/VictoriaMetrics",
                "tag_prefix": "v",
                "result_prefix": "victoria-metrics-",
                "role": "server",
            }
        ],
    },
    "victoriametrics-cluster": {
        "pin_file": "victoriametrics-cluster/benchmark.sh",
        "knobs": [
            {
                "env": "BENCH_VM_VERSION",
                "source": "github",
                "repo": "VictoriaMetrics/VictoriaMetrics",
                "tag_prefix": "v",
                "result_prefix": "victoria-metrics-cluster-",
                "role": "server",
            }
        ],
    },
    "elasticsearch": {
        "pin_file": "elasticsearch/benchmark.sh",
        "knobs": [
            {
                "env": "BENCH_ES_VERSION",
                "source": "github",
                "repo": "elastic/elasticsearch",
                "tag_prefix": "v",
                "result_prefix": "elasticsearch-",
                "role": "server",
            }
        ],
    },
    "thanos": {
        "pin_file": "thanos/benchmark.sh",
        "knobs": [
            {
                "env": "BENCH_THANOS_VERSION",
                "source": "github",
                "repo": "thanos-io/thanos",
                "tag_prefix": "v",
                "result_prefix": "thanos-",
                "role": "server",
            },
            {
                "env": "BENCH_THANOS_PROM_VERSION",
                "source": "github",
                "repo": "prometheus/prometheus",
                "tag_prefix": "v",
                "role": "ingest",
            },
        ],
    },
    "thanos-query-frontend": {
        "pin_file": "thanos/benchmark.sh",
        "knobs": [
            {
                "env": "BENCH_THANOS_VERSION",
                "source": "github",
                "repo": "thanos-io/thanos",
                "tag_prefix": "v",
                "result_prefix": "thanos-",
                "role": "server",
            },
            {
                "env": "BENCH_THANOS_PROM_VERSION",
                "source": "github",
                "repo": "prometheus/prometheus",
                "tag_prefix": "v",
                "role": "ingest",
            },
        ],
    },
}

ADAPTER_ORDER = tuple(ADAPTERS)

# Product names for the scheduler dispatch input.
TECHNOLOGIES: dict[str, tuple[str, ...]] = {
    "prometheus": ("prometheus", "thanos", "thanos-query-frontend"),
    "thanos": ("thanos", "thanos-query-frontend"),
    "victoriametrics": ("victoriametrics-single", "victoriametrics-cluster"),
    "mimir": ("mimir",),
    "cortex": ("cortex",),
    "elasticsearch": ("elasticsearch",),
}
TECHNOLOGY_ORDER = tuple(TECHNOLOGIES)
ASSIGN_RE = re.compile(r"^[A-Z][A-Z0-9_]+=[A-Za-z0-9._-]+$")
# A pin is written into a shell script, so only plain version text may land
# there. The value part of ASSIGN_RE, applied on its own.
VERSION_RE = re.compile(r"[A-Za-z0-9._-]+")
PIN_RE_TEMPLATE = r"\$\{{{env}:-([^}}]*)\}}"
INGEST_RE = re.compile(r"prometheus\s+([0-9][0-9A-Za-z.+-]*)")
# version_key drops the separator, so 3.2.0-rc.0 keys as (3, 2, 0, 0) and
# outranks the 3.2.0 release it precedes. GitHub's prerelease flag is not
# always set, so the tag text is filtered as well.
PRERELEASE_RE = re.compile(r"-(rc|alpha|beta|pre|snapshot|dev)", re.IGNORECASE)


class DiscoverError(RuntimeError):
    """Release discovery failed in a way that must not dispatch."""


def version_key(value: str) -> tuple[int, ...]:
    parts = re.findall(r"\d+", str(value or ""))
    return tuple(int(p) for p in parts) if parts else (0,)


def version_gt(left: str, right: str) -> bool:
    return version_key(left) > version_key(right)


def max_version(left: str, right: str) -> str:
    return left if version_key(left) >= version_key(right) else right


def strip_tag_prefix(tag: str, tag_prefix: str) -> str:
    text = str(tag or "").strip()
    prefix = tag_prefix or ""
    if prefix and text.startswith(prefix):
        return text[len(prefix) :]
    if text.startswith("v"):
        return text[1:]
    return text


def is_stable_release(release: Any) -> bool:
    if not isinstance(release, dict):
        return False
    if release.get("draft") or release.get("prerelease"):
        return False
    tag = str(release.get("tag_name") or "").strip()
    if not tag:
        return False
    return not PRERELEASE_RE.search(tag)


def select_highest_stable(releases: Any, *, tag_prefix: str, repo: str) -> str:
    versions = [
        strip_tag_prefix(release["tag_name"], tag_prefix)
        for release in (releases or [])
        if is_stable_release(release)
    ]
    versions = [version for version in versions if version]
    if not versions:
        raise DiscoverError(f"no stable release found for {repo}")
    return max(versions, key=version_key)


def strip_result_prefix(value: Any, prefix: str) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if prefix and text.startswith(prefix):
        return text[len(prefix) :]
    return text


def parse_ingest_prometheus(data: dict | None) -> str | None:
    if not isinstance(data, dict):
        return None
    topology = data.get("topology")
    ingest = topology.get("ingest") if isinstance(topology, dict) else None
    match = INGEST_RE.search(str(ingest or ""))
    if match:
        return match.group(1)
    return None


def pin_pattern(env: str) -> re.Pattern[str]:
    return re.compile(PIN_RE_TEMPLATE.format(env=re.escape(env)))


def pin_path(root: str, adapter: str) -> str:
    return os.path.join(root, ADAPTERS[adapter]["pin_file"])


def parse_pin_text(text: str, env: str) -> str | None:
    match = pin_pattern(env).search(text)
    if not match:
        return None
    return match.group(1).strip() or None


def parse_pin(root: str, adapter: str, env: str) -> str | None:
    path = pin_path(root, adapter)
    try:
        text = open(path).read()
    except OSError as error:
        raise DiscoverError(f"cannot read pin file {path}: {error}") from error
    return parse_pin_text(text, env)


def bump_pin_text(text: str, env: str, new_version: str) -> tuple[str, str | None]:
    """Raise the ${env:-...} default to new_version. Never lower it.

    Returns the new text and the version it replaced, or the original text
    and None when nothing moved.
    """
    # Result files come from the public sink, so the version text is
    # untrusted: anything beyond plain version characters is skipped.
    if not VERSION_RE.fullmatch(new_version or ""):
        return text, None
    old = parse_pin_text(text, env)
    if old is None or not version_gt(new_version, old):
        return text, None

    updated = pin_pattern(env).sub(f"${{{env}:-{new_version}}}", text)

    # The header comment repeats the default, so it goes stale on its own.
    literal = re.compile(rf"(?<![0-9A-Za-z.]){re.escape(old)}(?![0-9A-Za-z.])")
    lines = []
    for line in updated.split("\n"):
        if line.lstrip().startswith("#") and env in line:
            line = literal.sub(new_version, line)
        lines.append(line)
    return "\n".join(lines), old


def format_adapter_versions(mapping: dict[str, str]) -> str:
    items = [f"{key}={mapping[key]}" for key in sorted(mapping)]
    for item in items:
        if not ASSIGN_RE.fullmatch(item):
            raise DiscoverError(f"invalid adapter version assignment: {item!r}")
    return ",".join(items)


def board_versions(adapter: str, data: dict | None) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for knob in ADAPTERS[adapter]["knobs"]:
        env = knob["env"]
        if knob.get("role") == "ingest":
            out[env] = parse_ingest_prometheus(data)
            continue
        prefix = knob.get("result_prefix") or ""
        out[env] = strip_result_prefix((data or {}).get("version") if data else None, prefix)
    return out


def result_is_complete(data: Any, adapter: str) -> bool:
    if not isinstance(data, dict):
        return False
    if data.get("backend") != adapter:
        return False
    queries = data.get("queries")
    return isinstance(queries, list) and len(queries) > 0


def load_result(path: str) -> dict | None:
    try:
        with open(path) as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None
