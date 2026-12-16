import contextlib
import importlib.util
import io
import json
import pathlib
import tempfile
import unittest
import urllib.error

ROOT = pathlib.Path(__file__).parents[1]
MODULE_PATH = ROOT / "tools" / "check-board-provenance.py"

spec = importlib.util.spec_from_file_location("check_board_provenance", MODULE_PATH)
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


MASTER_HASH = "ad8622edd0fb0575cd5272f228490482ca522082"
NEWER_MASTER_HASH = "bd8622edd0fb0575cd5272f228490482ca522083"
PR_HASH = "67822dd915f667b8427e2b4f9d4525e73d17a8c4"
OFFICIAL = "ClickHouse local version 26.9.1.1150 (official build)."
PR_BUILD = "ClickHouse local version 26.9.1.1."


class FakeResponse(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
        return False


def status_opener(status_by_base):
    """An opener that answers the compare API from a base -> status map."""

    def opener(request):
        comparison = request.full_url.split("/compare/")[1]
        base, head = comparison.split("...")
        status = status_by_base.get((base, head), status_by_base.get(base))
        if isinstance(status, int):
            raise urllib.error.HTTPError(
                request.full_url,
                status,
                "boom",
                {},
                None,
            )
        return FakeResponse(json.dumps({"status": status}).encode())

    return opener


def error_opener(code):
    def opener(request):
        raise urllib.error.HTTPError(request.full_url, code, "boom", {}, None)

    return opener


def write_result(root, adapter, git_hash, version, *, date="20260911"):
    path = (
        pathlib.Path(root) / adapter / "results" / "L" / date / "m7g-4xlarge.json"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"backend": adapter, "version": version, "queries": [{"name": "q1"}]}
    if git_hash is not None:
        body["git_hash"] = git_hash
    path.write_text(json.dumps(body))
    return str(path.relative_to(root))


class CheckResultTests(unittest.TestCase):
    def check(self, *, adapter="clickhouse", git_hash, version, opener):
        with tempfile.TemporaryDirectory() as root:
            rel = write_result(root, adapter, git_hash, version)
            return checker.check_result(rel, root=root, opener=opener)

    def test_accepts_official_build_on_master(self):
        accepted, reason = self.check(
            git_hash=MASTER_HASH,
            version=OFFICIAL,
            opener=status_opener({MASTER_HASH: "ahead"}),
        )
        self.assertTrue(accepted)
        self.assertEqual(reason, "")

    def test_accepts_master_tip_itself(self):
        accepted, _ = self.check(
            git_hash=MASTER_HASH,
            version=OFFICIAL,
            opener=status_opener({MASTER_HASH: "identical"}),
        )
        self.assertTrue(accepted)

    def test_rejects_version_without_official_build_marker(self):
        accepted, reason = self.check(
            git_hash=MASTER_HASH,
            version=PR_BUILD,
            opener=status_opener({MASTER_HASH: "ahead"}),
        )
        self.assertFalse(accepted)
        self.assertIn("official build", reason)

    def test_rejects_diverged_git_hash(self):
        accepted, reason = self.check(
            git_hash=PR_HASH,
            version=OFFICIAL,
            opener=status_opener({PR_HASH: "diverged"}),
        )
        self.assertFalse(accepted)
        self.assertIn("not an ancestor", reason)

    def test_rejects_unknown_git_hash(self):
        accepted, reason = self.check(
            git_hash=PR_HASH,
            version=OFFICIAL,
            opener=error_opener(404),
        )
        self.assertFalse(accepted)
        self.assertIn("not an ancestor", reason)

    def test_rejects_when_the_api_fails(self):
        accepted, reason = self.check(
            git_hash=MASTER_HASH,
            version=OFFICIAL,
            opener=error_opener(500),
        )
        self.assertFalse(accepted)
        self.assertIn("cannot confirm", reason)

    def test_accepts_missing_git_hash_with_official_build(self):
        accepted, reason = self.check(
            git_hash=None,
            version=OFFICIAL,
            opener=error_opener(500),
        )
        self.assertTrue(accepted)
        self.assertEqual(reason, "")

    def test_rejects_missing_git_hash_without_official_build(self):
        accepted, reason = self.check(
            git_hash=None,
            version=PR_BUILD,
            opener=error_opener(500),
        )
        self.assertFalse(accepted)
        self.assertIn("official build", reason)

    def test_accepts_a_non_clickhouse_adapter_unchecked(self):
        accepted, reason = self.check(
            adapter="victoriametrics-single",
            git_hash=PR_HASH,
            version=PR_BUILD,
            opener=error_opener(500),
        )
        self.assertTrue(accepted)
        self.assertEqual(reason, "")

    def test_rejects_a_hash_that_is_not_an_ancestor(self):
        accepted, reason = self.check(
            adapter="clickhouse",
            git_hash=PR_HASH,
            version=OFFICIAL,
            opener=status_opener({PR_HASH: "diverged"}),
        )
        self.assertFalse(accepted)
        self.assertIn("not an ancestor", reason)

    def test_rejects_an_unreadable_result(self):
        with tempfile.TemporaryDirectory() as root:
            rel = "clickhouse/results/L/20260911/m7g-4xlarge.json"
            accepted, reason = checker.check_result(rel, root=root, opener=None)
        self.assertFalse(accepted)
        self.assertIn("unreadable", reason)

    def test_rejects_a_hash_ahead_of_master(self):
        # master is behind the recorded hash, so the hash is not reachable
        # from master.
        accepted, reason = self.check(
            git_hash=MASTER_HASH,
            version=OFFICIAL,
            opener=status_opener({MASTER_HASH: "behind"}),
        )
        self.assertFalse(accepted)
        self.assertIn("not an ancestor", reason)


class VerdictOutputTests(unittest.TestCase):
    def test_main_prints_one_verdict_per_path(self):
        with tempfile.TemporaryDirectory() as root:
            good = write_result(
                root, "victoriametrics-single", None, "v1.2.3", date="20260910"
            )
            bad = write_result(
                root, "clickhouse", PR_HASH, PR_BUILD
            )
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = checker.main(["--root", root, good, bad])
        self.assertEqual(code, 0)
        lines = buffer.getvalue().strip().split("\n")
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith(f"KEEP\t{good}\t"))
        self.assertTrue(lines[1].startswith(f"REJECT\t{bad}\t"))


if __name__ == "__main__":
    unittest.main()
