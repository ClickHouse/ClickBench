import importlib.util
import pathlib

import pytest

TOOLS = pathlib.Path(__file__).parent
spec = importlib.util.spec_from_file_location("open_version_upgrades", TOOLS / "open-version-upgrades.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


def release(tag, **fields):
    return {"tag_name": tag, "draft": False, "prerelease": False, **fields}


def test_highest_stable_is_not_the_most_recent():
    releases = [release("v9.5.10"), release("v9.6.0"), release("v9.7.0", prerelease=True),
                release("v9.8.0", draft=True), release("v9.9.0-rc.1"), release("v9.5.9")]
    assert tool.highest_stable(releases, "v") == "9.6.0"
    assert tool.highest_stable([release("mimir-3.2.7"), release("helm-9.0.0")], "mimir-") == "3.2.7"


@pytest.mark.parametrize("releases", [[], {"message": "rate limit"}, [release("v1.0;rm")]])
def test_no_usable_release_is_an_error(releases):
    with pytest.raises(tool.UpgradeError):
        tool.highest_stable(releases, "v")


def test_raise_pin():
    text = '#   BENCH_X_VERSION  default 3.9.0\n# built on 3.9.0\nV="${BENCH_X_VERSION:-3.9.0}"\n'
    assert tool.raise_pin(text, "BENCH_X_VERSION", "3.10.0") == (
        '#   BENCH_X_VERSION  default 3.10.0\n# built on 3.9.0\nV="${BENCH_X_VERSION:-3.10.0}"\n')
    assert tool.raise_pin(text, "BENCH_X_VERSION", "3.8.9") == text


def test_every_pin_exists():
    for product in tool.PRODUCTS.values():
        for path, env in product["pins"]:
            tool.read_pin((tool.ROOT / path).read_text(), env)


@pytest.fixture
def github(monkeypatch):
    state = {"open": {}, "closed": {}, "created": []}
    monkeypatch.setattr(tool, "fetch_releases", lambda repo: [release("v999.0.0"), release("mimir-999.0.0")])
    monkeypatch.setattr(tool, "pull_requests", lambda product, which: state[which].get(product, []))

    def create(product, version, title, texts):
        state["created"].append((product, title, sorted(texts)))
        return f"https://pr/{product}"

    monkeypatch.setattr(tool, "open_pull_request", create)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    return state


def run_main(monkeypatch, *argv):
    monkeypatch.setattr("sys.argv", ["open-version-upgrades.py", *argv])
    return tool.main()


def test_one_pull_request_per_product_and_thanos_waits(github, monkeypatch, capsys):
    assert run_main(monkeypatch) == 0
    assert [c[0] for c in github["created"]] == [
        "prometheus", "victoriametrics", "mimir", "cortex", "elasticsearch"]
    assert github["created"][0][1:] == (
        "timeseries: Prometheus 999.0.0", ["prometheus/benchmark.sh", "thanos/benchmark.sh"])
    assert "thanos: 999.0.0 waits for https://pr/prometheus" in capsys.readouterr().out


def test_open_thanos_upgrade_holds_prometheus(github, monkeypatch):
    github["open"]["thanos"] = [{"url": "https://pr/1", "title": "t", "state": "OPEN"}]
    run_main(monkeypatch, "--product", "prometheus")
    assert github["created"] == []


@pytest.mark.parametrize("state, version, proposed", [
    ("CLOSED", "999.0.0", False), ("MERGED", "999.0.0", True), ("CLOSED", "998.0.0", True)])
def test_a_rejected_release_is_not_proposed_again(github, monkeypatch, state, version, proposed):
    github["closed"]["cortex"] = [
        {"url": "https://pr/1", "title": f"timeseries: Cortex {version}", "state": state}]
    run_main(monkeypatch, "--product", "cortex")
    assert bool(github["created"]) is proposed


def test_one_failure_does_not_stop_the_others(github, monkeypatch):
    def fetch(repo):
        if repo == "grafana/mimir":
            raise tool.UpgradeError("HTTP 502")
        return [release("v999.0.0")]

    monkeypatch.setattr(tool, "fetch_releases", fetch)
    assert run_main(monkeypatch) == 1
    assert "elasticsearch" in [c[0] for c in github["created"]]
