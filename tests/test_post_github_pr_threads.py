import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = (
    REPO_ROOT / "plugins" / "combined-review" / "scripts" / "post-github-pr-threads.py"
)


def load_module():
    spec = importlib.util.spec_from_file_location("post_github_pr_threads", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


ANALYZED_SHA = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
CURRENT_SHA = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

THREADS = [{"path": "foo.py", "line": 3, "body": "nit"}]


def make_comment(cid, path, line, author, body="see PR", outdated=False):
    """A thread-starting review comment. Outdated ones report `line: null`."""
    return {
        "id": cid,
        "path": path,
        "line": None if outdated else line,
        "original_line": line,
        "user": {"login": author},
        "body": body,
    }


def make_gh_api(
    head_sha, comments=(), comments_raw=None, sent_payloads=None, response_side=None
):
    """Fake gh_api: GET returns head.sha / review comments, POST 'succeeds'.

    The payload file is deleted right after the call, so what was sent is captured here.
    `response_side` overrides the side the created comment reports back.
    """

    def fake(path, method=None, headers=None, input_file=None, paginate=False):
        if method == "POST":
            sent = json.loads(Path(input_file).read_text())
            if sent_payloads is not None:
                sent_payloads.append(sent)
            return (
                json.dumps(
                    {
                        "id": 111,
                        "path": sent["path"],
                        "line": sent["line"],
                        "side": response_side or sent["side"],
                    }
                ),
                "",
            )
        if "/comments" in path:
            if comments_raw is not None:
                return comments_raw, ""
            return json.dumps(list(comments)), ""
        return json.dumps({"head": {"sha": head_sha}}), ""

    return fake


class PostGithubPrThreadsTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.threads_file = Path(self.temp_dir.name) / "threads.json"
        self.write_threads(THREADS)

    def tearDown(self):
        self.temp_dir.cleanup()

    def write_threads(self, threads):
        self.threads_file.write_text(json.dumps(threads), encoding="utf-8")

    def run_main(self, module):
        with patch(
            "sys.argv",
            [
                "post-github-pr-threads.py",
                "--repo",
                "owner/repo",
                "--pr",
                "1",
                "--threads",
                str(self.threads_file),
                "--expected-head",
                ANALYZED_SHA,
            ],
        ):
            with self.assertRaises(SystemExit) as cm:
                module.main()
        return cm.exception

    def test_head_mismatch_posts_nothing_and_exits_nonzero(self):
        module = load_module()
        with patch.object(module, "gh_api", side_effect=make_gh_api(CURRENT_SHA)) as mock_api:
            exc = self.run_main(module)

        self.assertNotEqual(exc.code, 0)
        message = str(exc.code)
        self.assertIn(ANALYZED_SHA, message)
        self.assertIn(CURRENT_SHA, message)

        # Only the pull GET happened; no POST was ever sent.
        mock_api.assert_called_once()
        for call in mock_api.call_args_list:
            self.assertNotEqual(call.kwargs.get("method"), "POST")

    def test_head_match_posts_threads_normally(self):
        module = load_module()
        sent_payloads = []
        fake = make_gh_api(ANALYZED_SHA, sent_payloads=sent_payloads)
        with patch.object(module, "gh_api", side_effect=fake) as mock_api:
            exc = self.run_main(module)

        self.assertEqual(exc.code, 0)
        posts = [c for c in mock_api.call_args_list if c.kwargs.get("method") == "POST"]
        self.assertEqual(len(posts), 1)
        sent = sent_payloads[0]
        # The line goes as an integer on the RIGHT side, pinned to the verified head.
        self.assertEqual(sent["line"], 3)
        self.assertEqual(sent["side"], "RIGHT")
        self.assertEqual(sent["commit_id"], ANALYZED_SHA)
        self.assertNotIn("position", sent)

    def test_last_line_names_the_pr_author(self):
        module = load_module()
        base = make_gh_api(ANALYZED_SHA)

        def fake(path, **kw):
            if path == "users/jdoe":
                return json.dumps({"name": "Jane Doe"}), ""
            if path.endswith("/pulls/1"):
                return json.dumps({"head": {"sha": ANALYZED_SHA}, "user": {"login": "jdoe"},
                                   "html_url": "https://github.com/o/r/pull/1"}), ""
            return base(path, **kw)

        out = io.StringIO()
        with patch.object(module, "gh_api", side_effect=fake), redirect_stdout(out):
            self.run_main(module)
        self.assertEqual(out.getvalue().splitlines()[-1],
                         "Jane Doe (@jdoe) · https://github.com/o/r/pull/1")

    def test_author_without_a_profile_name_is_the_login(self):
        module = load_module()
        pr = {"user": {"login": "jdoe"}, "html_url": "https://github.com/o/r/pull/1"}
        with patch.object(module, "gh_api", return_value=(json.dumps({"name": None}), "")):
            self.assertEqual(module.author_line(pr), "@jdoe · https://github.com/o/r/pull/1")

    def test_author_name_read_that_fails_falls_back_to_the_login(self):
        module = load_module()
        pr = {"user": {"login": "jdoe"}, "html_url": "https://github.com/o/r/pull/1"}
        with patch.object(module, "gh_api", return_value=("", "HTTP 404")):
            self.assertEqual(module.author_line(pr), "@jdoe · https://github.com/o/r/pull/1")

    def test_pr_without_an_author_prints_no_author_line(self):
        module = load_module()
        with patch.object(module, "gh_api") as mock_api:
            self.assertEqual(module.author_line({"user": None, "html_url": "u"}), "")
        mock_api.assert_not_called()
        out = io.StringIO()
        with patch.object(module, "gh_api", side_effect=make_gh_api(ANALYZED_SHA)), \
                redirect_stdout(out):
            self.run_main(module)
        self.assertTrue(out.getvalue().splitlines()[-1].startswith("--- "))

    def test_author_line_stays_last_when_the_branch_moved_while_posting(self):
        module = load_module()
        heads = iter([ANALYZED_SHA, "newer"])
        base = make_gh_api(ANALYZED_SHA)

        def fake(path, **kw):
            if path == "users/jdoe":
                return json.dumps({"name": "Jane Doe"}), ""
            if path.endswith("/pulls/1"):
                return json.dumps({"head": {"sha": next(heads)}, "user": {"login": "jdoe"},
                                   "html_url": "https://github.com/o/r/pull/1"}), ""
            return base(path, **kw)

        out, err = io.StringIO(), io.StringIO()
        with patch.object(module, "gh_api", side_effect=fake), redirect_stdout(out), \
                patch("sys.stderr", err):
            exc = self.run_main(module)
        self.assertEqual(exc.code, 1)
        self.assertIn("branch moved while posting", err.getvalue())
        self.assertEqual(out.getvalue().splitlines()[-1],
                         "Jane Doe (@jdoe) · https://github.com/o/r/pull/1")

    def test_own_thread_on_the_same_line_is_not_posted_again(self):
        module = load_module()
        existing = [make_comment(7, "foo.py", 3, "me")]
        with patch.object(
            module, "gh_api", side_effect=make_gh_api(ANALYZED_SHA, existing)
        ) as mock_api:
            exc = self.run_main(module)

        # A dedup skip is not a failure.
        self.assertEqual(exc.code, 0)
        self.assertEqual(
            [c for c in mock_api.call_args_list if c.kwargs.get("method") == "POST"], []
        )

    def test_outdated_own_thread_still_dedups_via_original_line(self):
        module = load_module()
        existing = [make_comment(7, "foo.py", 3, "me", outdated=True)]
        with patch.object(
            module, "gh_api", side_effect=make_gh_api(ANALYZED_SHA, existing)
        ) as mock_api:
            exc = self.run_main(module)

        self.assertEqual(exc.code, 0)
        self.assertEqual(
            [c for c in mock_api.call_args_list if c.kwargs.get("method") == "POST"], []
        )

    def test_second_page_of_comments_is_read(self):
        module = load_module()
        # `gh api --paginate` concatenates one JSON array per page.
        page1 = json.dumps([make_comment(1, "other.py", 10, "someone")])
        page2 = json.dumps([make_comment(2, "foo.py", 3, "someone", body="ABC-123 known")])
        with patch.object(
            module,
            "gh_api",
            side_effect=make_gh_api(ANALYZED_SHA, comments_raw=page1 + "\n" + page2),
        ) as mock_api:
            exc = self.run_main(module)

        # The match lives on page 2: without multi-page decoding it would be posted again.
        self.assertEqual(exc.code, 0)
        self.assertEqual(
            [c for c in mock_api.call_args_list if c.kwargs.get("method") == "POST"], []
        )

    def test_one_failed_thread_makes_the_exit_code_nonzero(self):
        module = load_module()
        self.write_threads(
            [
                {"path": "foo.py", "line": 3, "body": "nit"},
                {"path": "bar.py", "line": 9, "body": "nit"},
            ]
        )
        base = make_gh_api(ANALYZED_SHA)

        def fake(path, method=None, headers=None, input_file=None, paginate=False):
            if method == "POST":
                sent = json.loads(Path(input_file).read_text())
                if sent["path"] == "bar.py":
                    return "", "422 Unprocessable Entity: line must be part of the diff"
            return base(path, method, headers, input_file, paginate)

        with patch.object(module, "gh_api", side_effect=fake) as mock_api:
            exc = self.run_main(module)

        # One posted, one rejected -> partial success is still a failure.
        self.assertNotEqual(exc.code, 0)
        self.assertEqual(
            len([c for c in mock_api.call_args_list if c.kwargs.get("method") == "POST"]), 2
        )

    def test_left_side_comment_does_not_block_a_right_side_finding(self):
        module = load_module()
        # Same file, same line number, but the other side of the diff - a different place.
        left = make_comment(7, "foo.py", 3, "someone")
        left["side"] = "LEFT"
        sent_payloads = []
        fake = make_gh_api(ANALYZED_SHA, [left], sent_payloads=sent_payloads)
        with patch.object(module, "gh_api", side_effect=fake) as mock_api:
            exc = self.run_main(module)

        self.assertEqual(exc.code, 0)
        posts = [c for c in mock_api.call_args_list if c.kwargs.get("method") == "POST"]
        self.assertEqual(len(posts), 1)
        self.assertEqual(sent_payloads[0]["side"], "RIGHT")

    def test_removed_line_is_posted_on_the_left_side(self):
        module = load_module()
        self.write_threads([{"path": "foo.py", "old_line": 7, "body": "nit"}])
        sent_payloads = []
        fake = make_gh_api(ANALYZED_SHA, sent_payloads=sent_payloads)
        with patch.object(module, "gh_api", side_effect=fake):
            exc = self.run_main(module)

        self.assertEqual(exc.code, 0)
        self.assertEqual(sent_payloads[0]["side"], "LEFT")
        self.assertEqual(sent_payloads[0]["line"], 7)

    def test_left_comment_on_the_removed_line_is_not_posted_again(self):
        module = load_module()
        self.write_threads([{"path": "foo.py", "old_line": 7, "body": "nit"}])
        left = make_comment(7, "foo.py", 7, "someone")
        left["side"] = "LEFT"
        with patch.object(
            module, "gh_api", side_effect=make_gh_api(ANALYZED_SHA, [left])
        ) as mock_api:
            exc = self.run_main(module)

        self.assertEqual(exc.code, 0)
        self.assertEqual(
            [c for c in mock_api.call_args_list if c.kwargs.get("method") == "POST"], []
        )

    def test_thread_with_both_line_and_old_line_is_refused(self):
        module = load_module()
        self.write_threads([{"path": "foo.py", "line": 3, "old_line": 7, "body": "nit"}])
        with patch.object(
            module, "gh_api", side_effect=make_gh_api(ANALYZED_SHA)
        ) as mock_api:
            exc = self.run_main(module)

        self.assertNotEqual(exc.code, 0)
        self.assertEqual(
            [c for c in mock_api.call_args_list if c.kwargs.get("method") == "POST"], []
        )

    def test_removed_line_that_came_back_on_the_right_side_is_an_error(self):
        module = load_module()
        self.write_threads([{"path": "foo.py", "old_line": 7, "body": "nit"}])
        # The comment was created, but on the new file's line 7 - a different place.
        fake = make_gh_api(ANALYZED_SHA, response_side="RIGHT")
        out = io.StringIO()
        with patch.object(module, "gh_api", side_effect=fake), redirect_stdout(out):
            exc = self.run_main(module)

        self.assertNotEqual(exc.code, 0)
        self.assertIn("[ERR] foo.py:7 (removed)", out.getvalue())
        self.assertNotIn("[OK ]", out.getvalue())

    def test_malformed_second_thread_stops_the_run_before_the_first_is_posted(self):
        module = load_module()
        for bad in (
            {"path": "bar.py", "line": 3, "old_line": 7, "body": "nit"},
            {"path": "bar.py", "body": "nit"},
            {"path": "bar.py", "line": "soon", "body": "nit"},
            {"line": 3, "body": "nit"},
            {"path": "bar.py", "line": 3},
            {"path": "bar.py", "line": 3, "body": "   "},
            {"path": "bar.py", "line": 3, "body": 5},
            {"path": 5, "line": 3, "body": "nit"},
            {"path": "", "line": 3, "body": "nit"},
            {"path": "bar.py", "line": True, "body": "nit"},
            {"path": "bar.py", "line": 0, "body": "nit"},
            {"path": "bar.py", "line": "3", "body": "nit"},
            {"path": "bar.py", "old_line": -1, "body": "nit"},
            {"path": "bar.py", "line": 3.0, "body": "nit"},
            "bar.py:3 nit",
            ["bar.py", 3, "nit"],
        ):
            with self.subTest(bad=bad):
                self.write_threads([{"path": "foo.py", "line": 3, "body": "nit"}, bad])
                with patch.object(
                    module, "gh_api", side_effect=make_gh_api(ANALYZED_SHA)
                ) as mock_api:
                    exc = self.run_main(module)

                self.assertIn("threads[2]", str(exc.code))
                self.assertIn("nothing posted", str(exc.code))
                self.assertEqual(mock_api.call_args_list, [])

    def test_threads_file_that_is_not_a_list_stops_the_run(self):
        module = load_module()
        self.write_threads({"path": "foo.py", "line": 3, "body": "nit"})
        with patch.object(
            module, "gh_api", side_effect=make_gh_api(ANALYZED_SHA)
        ) as mock_api:
            exc = self.run_main(module)

        self.assertIn("JSON list", str(exc.code))
        self.assertIn("nothing posted", str(exc.code))
        self.assertEqual(mock_api.call_args_list, [])

    def test_paginated_call_that_fails_midway_aborts(self):
        module = load_module()
        # Page 1 arrived, page 2 died: stdout is valid JSON but incomplete.
        completed = SimpleNamespace(
            stdout=json.dumps([make_comment(1, "foo.py", 3, "me")]),
            stderr="API rate limit exceeded",
            returncode=1,
        )
        with patch.object(module.subprocess, "run", return_value=completed):
            with self.assertRaises(SystemExit) as cm:
                module.gh_api("repos/o/r/pulls/1/comments", paginate=True)

        # A partial page read as complete is what makes the dedup post duplicates.
        self.assertNotEqual(cm.exception.code, 0)
        self.assertIn("rate limit", str(cm.exception.code))

    def test_unreadable_comments_abort_instead_of_posting(self):
        module = load_module()
        base = make_gh_api(ANALYZED_SHA)

        def fake(path, method=None, headers=None, input_file=None, paginate=False):
            if "/comments" in path and method != "POST":
                return "", "401 Unauthorized"       # gh failed: empty stdout
            return base(path, method, headers, input_file, paginate)

        with patch.object(module, "gh_api", side_effect=fake) as mock_api:
            exc = self.run_main(module)

        # Can't tell own threads from new lines -> abort, never post blind duplicates.
        self.assertNotEqual(exc.code, 0)
        self.assertEqual(
            [c for c in mock_api.call_args_list if c.kwargs.get("method") == "POST"], []
        )


class MatchThreadTest(unittest.TestCase):
    """`match_thread` decides whether a finding is already covered. A false match
    means the finding is silently dropped as [DUP] and never posted, so the
    discrimination between path, line and side is tested directly."""

    def setUp(self):
        self.module = load_module()
        self.mine = make_comment(1, "foo.py", 3, "me")
        self.theirs = make_comment(2, "foo.py", 3, "someone")

    def match(self, comments, path="foo.py", line=3, side="RIGHT"):
        return self.module.match_thread(comments, path, line, side)

    def test_no_threads_at_all(self):
        self.assertEqual(self.match([]), ("post", None))

    def test_own_thread_on_the_line(self):
        self.assertEqual(self.match([self.mine]), ("dup", 1))

    def test_other_authors_thread_blocks_the_line_too(self):
        self.assertEqual(self.match([self.theirs]), ("dup", 2))

    def test_same_line_other_path(self):
        self.assertEqual(self.match([make_comment(3, "bar.py", 3, "me")]), ("post", None))

    def test_same_path_other_line(self):
        self.assertEqual(self.match([make_comment(4, "foo.py", 9, "me")]), ("post", None))

    def test_left_side_never_matches(self):
        c = make_comment(5, "foo.py", 3, "someone")
        c["side"] = "LEFT"
        self.assertEqual(self.match([c]), ("post", None))

    def test_left_side_finding_matches_a_left_comment(self):
        c = make_comment(5, "foo.py", 3, "someone")
        c["side"] = "LEFT"
        self.assertEqual(self.match([c], side="LEFT"), ("dup", 5))

    def test_left_side_finding_ignores_a_right_comment(self):
        self.assertEqual(self.match([self.mine], side="LEFT"), ("post", None))

    def test_a_reply_never_matches_on_its_own(self):
        reply = make_comment(6, "foo.py", 3, "someone")
        reply["in_reply_to_id"] = 99
        self.assertEqual(self.match([reply]), ("post", None))

    def test_outdated_thread_matches_on_original_line(self):
        c = make_comment(7, "foo.py", 3, "me", outdated=True)
        self.assertEqual(self.match([c]), ("dup", 7))

    def outdated_left(self):
        # What the REST API returns for a LEFT comment that went outdated: `line` is
        # null, `original_line` keeps the number, `side` stays "LEFT". There is no
        # `original_side` field.
        c = make_comment(8, "foo.py", 3, "me", outdated=True)
        c["side"] = "LEFT"
        return c

    def test_outdated_left_thread_blocks_a_left_finding(self):
        self.assertEqual(self.match([self.outdated_left()], side="LEFT"), ("dup", 8))

    def test_outdated_left_thread_does_not_block_a_right_finding(self):
        self.assertEqual(self.match([self.outdated_left()]), ("post", None))


if __name__ == "__main__":
    unittest.main()
