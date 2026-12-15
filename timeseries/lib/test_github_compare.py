import io
import json
import unittest
import urllib.error

from lib import github_compare

REPO = "ClickHouse/ClickHouse"
BASE = "67822dd915f667b8427e2b4f9d4525e73d17a8c4"


class FakeResponse(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
        return False


def payload_opener(payload, *, calls=None):
    def opener(request):
        if calls is not None:
            calls.append(request.full_url)
        return FakeResponse(json.dumps(payload).encode())

    return opener


def error_opener(code):
    def opener(request):
        raise urllib.error.HTTPError(request.full_url, code, "boom", {}, None)

    return opener


class CompareStatusTests(unittest.TestCase):
    def test_returns_the_status_field(self):
        calls = []
        status = github_compare.compare_status(
            REPO, BASE, "master", opener=payload_opener({"status": "diverged"}, calls=calls)
        )
        self.assertEqual(status, "diverged")
        self.assertEqual(
            calls,
            [f"https://api.github.com/repos/{REPO}/compare/{BASE}...master"],
        )

    def test_rejects_a_response_without_a_status(self):
        with self.assertRaises(github_compare.GitHubError):
            github_compare.compare_status(
                REPO, BASE, "master", opener=payload_opener({})
            )

    def test_maps_404_to_not_found(self):
        with self.assertRaises(github_compare.GitHubNotFound):
            github_compare.compare_status(
                REPO, BASE, "master", opener=error_opener(404)
            )

    def test_other_http_errors_raise_github_error(self):
        with self.assertRaises(github_compare.GitHubError) as caught:
            github_compare.compare_status(
                REPO, BASE, "master", opener=error_opener(502)
            )
        self.assertNotIsInstance(caught.exception, github_compare.GitHubNotFound)


class IsAncestorTests(unittest.TestCase):
    def test_ahead_and_identical_are_ancestors(self):
        for status in ("ahead", "identical"):
            with self.subTest(status=status):
                self.assertTrue(
                    github_compare.is_ancestor(
                        REPO, BASE, "master",
                        opener=payload_opener({"status": status}),
                    )
                )

    def test_behind_and_diverged_are_not_ancestors(self):
        for status in ("behind", "diverged"):
            with self.subTest(status=status):
                self.assertFalse(
                    github_compare.is_ancestor(
                        REPO, BASE, "master",
                        opener=payload_opener({"status": status}),
                    )
                )

    def test_unknown_commit_is_not_an_ancestor(self):
        self.assertFalse(
            github_compare.is_ancestor(
                REPO, BASE, "master", opener=error_opener(404)
            )
        )

    def test_an_api_failure_propagates(self):
        with self.assertRaises(github_compare.GitHubError):
            github_compare.is_ancestor(
                REPO, BASE, "master", opener=error_opener(500)
            )


class CompareUrlTests(unittest.TestCase):
    def test_encodes_refs_and_adds_per_page(self):
        url = github_compare.compare_url(REPO, "a/b", "master", per_page=100)
        self.assertEqual(
            url,
            f"https://api.github.com/repos/{REPO}/compare/a%2Fb...master?per_page=100",
        )


if __name__ == "__main__":
    unittest.main()
