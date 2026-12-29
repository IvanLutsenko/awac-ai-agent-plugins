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
    REPO_ROOT / "plugins" / "combined-review" / "scripts" / "post-gitlab-mr-threads.py"
)


def load_module():
    spec = importlib.util.spec_from_file_location("post_gitlab_mr_threads", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


ANALYZED_SHA = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
CURRENT_SHA = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

THREADS = [{"path": "foo.py", "line": 3, "body": "nit"}]


def make_discussion(disc_id, path, line, author, body="see MR", position=True):
    note = {"author": {"username": author}, "body": body}
    # head_sha: where GitLab keeps a thread whose line did not change - the current head
    note["position"] = {"new_path": path, "new_line": line, "head_sha": ANALYZED_SHA} if position else None
    return {"id": disc_id, "notes": [note]}


def make_old_discussion(disc_id, old_path, old_line, new_line=None):
    position = {"old_path": old_path, "old_line": old_line, "new_line": new_line, "head_sha": ANALYZED_SHA}
    return {"id": disc_id, "notes": [{"author": {"username": "someone"}, "position": position}]}


def make_echo_glab_api(head_sha, sent, discussions=(), echo=None):
    """Fake glab_api whose POST answers with the position it was sent (or `echo`)."""
    base = None

    def fake(path, method=None, headers=None, input_file=None, paginate=False):
        if method == "POST":
            payload = json.loads(Path(input_file).read_text())
            sent.append(payload)
            position = echo if echo is not None else payload["position"]
            note = {"type": "DiffNote", "position": position}
            return json.dumps({"id": "1234567890abcdef", "notes": [note]}), ""
        return base(path, method, headers, input_file, paginate)

    base = make_glab_api(head_sha, discussions)
    return fake


def make_glab_api(head_sha, discussions=()):
    """Fake glab_api: GET returns diff_refs / discussions, POST 'succeeds'."""

    def fake(path, method=None, headers=None, input_file=None, paginate=False):
        if method == "POST":
            return (
                json.dumps(
                    {
                        "id": "1234567890abcdef",
                        "notes": [
                            {"type": "DiffNote", "position": {"new_line": 3}}
                        ],
                    }
                ),
                "",
            )
        if "/discussions" in path:
            return json.dumps(list(discussions)), ""
        return (
            json.dumps(
                {
                    "diff_refs": {
                        "base_sha": "base",
                        "start_sha": "start",
                        "head_sha": head_sha,
                    }
                }
            ),
            "",
        )

    return fake


class PostGitlabMrThreadsTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.threads_file = Path(self.temp_dir.name) / "threads.json"
        self.threads_file.write_text(json.dumps(THREADS), encoding="utf-8")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_head_mismatch_posts_nothing_and_exits_nonzero(self):
        module = load_module()
        fake_glab_api = make_glab_api(CURRENT_SHA)

        with patch.object(module, "glab_api", side_effect=fake_glab_api) as mock_api:
            with patch(
                "sys.argv",
                [
                    "post-gitlab-mr-threads.py",
                    "--repo",
                    "group/project",
                    "--mr",
                    "1",
                    "--threads",
                    str(self.threads_file),
                    "--expected-head",
                    ANALYZED_SHA,
                ],
            ):
                with self.assertRaises(SystemExit) as cm:
                    module.main()

        self.assertNotEqual(cm.exception.code, 0)
        self.assertIsNotNone(cm.exception.code)
        message = str(cm.exception.code)
        self.assertIn(ANALYZED_SHA, message)
        self.assertIn(CURRENT_SHA, message)

        # Only the diff_refs GET happened; no POST was ever sent.
        mock_api.assert_called_once()
        for call in mock_api.call_args_list:
            self.assertNotEqual(call.kwargs.get("method"), "POST")

    def test_head_match_posts_threads_normally(self):
        module = load_module()
        fake_glab_api = make_glab_api(ANALYZED_SHA)

        with patch.object(module, "glab_api", side_effect=fake_glab_api) as mock_api:
            with patch(
                "sys.argv",
                [
                    "post-gitlab-mr-threads.py",
                    "--repo",
                    "group/project",
                    "--mr",
                    "1",
                    "--threads",
                    str(self.threads_file),
                    "--expected-head",
                    ANALYZED_SHA,
                ],
            ):
                with self.assertRaises(SystemExit) as cm:
                    module.main()

        self.assertEqual(cm.exception.code, 0)

        post_calls = [
            call for call in mock_api.call_args_list if call.kwargs.get("method") == "POST"
        ]
        self.assertEqual(len(post_calls), 1)

    def test_last_line_names_the_mr_author(self):
        module = load_module()
        base = make_glab_api(ANALYZED_SHA)

        def fake(path, **kw):
            if path.endswith("/merge_requests/1"):
                return json.dumps({
                    "diff_refs": {"base_sha": "b", "start_sha": "s", "head_sha": ANALYZED_SHA},
                    "author": {"name": "Jane Doe", "username": "jdoe"},
                    "web_url": "https://gitlab.example/g/p/-/merge_requests/1",
                }), ""
            return base(path, **kw)

        out = io.StringIO()
        argv = ["post-gitlab-mr-threads.py", "--repo", "group/project", "--mr", "1",
                "--threads", str(self.threads_file), "--expected-head", ANALYZED_SHA]
        with patch.object(module, "glab_api", side_effect=fake), patch("sys.argv", argv), \
                redirect_stdout(out), self.assertRaises(SystemExit):
            module.main()
        self.assertEqual(out.getvalue().splitlines()[-1],
                         "Jane Doe (@jdoe) · https://gitlab.example/g/p/-/merge_requests/1")

    def test_author_without_a_name_is_the_login(self):
        module = load_module()
        mr = {"author": {"username": "jdoe"}, "web_url": "https://gitlab.example/mr/1"}
        self.assertEqual(module.author_line(mr), "@jdoe · https://gitlab.example/mr/1")

    def test_mr_without_an_author_prints_no_author_line(self):
        module = load_module()
        self.assertEqual(module.author_line({"author": None, "web_url": "u"}), "")
        out = io.StringIO()
        argv = ["post-gitlab-mr-threads.py", "--repo", "group/project", "--mr", "1",
                "--threads", str(self.threads_file), "--expected-head", ANALYZED_SHA]
        with patch.object(module, "glab_api", side_effect=make_glab_api(ANALYZED_SHA)), \
                patch("sys.argv", argv), redirect_stdout(out), self.assertRaises(SystemExit):
            module.main()
        self.assertTrue(out.getvalue().splitlines()[-1].startswith("--- "))

    def test_thread_left_on_an_older_revision_does_not_hide_the_finding(self):
        module = load_module()
        existing = [make_discussion("d1", "foo.py", 3, "me")]
        existing[0]["notes"][0]["position"]["head_sha"] = "an-older-head"
        with patch.object(module, "glab_api", side_effect=make_glab_api(ANALYZED_SHA, existing)) as mock_api:
            with patch("sys.argv", ["post-gitlab-mr-threads.py", "--repo", "group/project", "--mr", "1",
                                    "--threads", str(self.threads_file), "--expected-head", ANALYZED_SHA]):
                try:
                    module.main()
                except SystemExit:
                    pass
        self.assertTrue([c for c in mock_api.call_args_list if c.kwargs.get("method") == "POST"])

    def test_own_thread_on_the_same_line_is_not_posted_again(self):
        module = load_module()
        existing = [make_discussion("d1", "foo.py", 3, "me")]
        fake_glab_api = make_glab_api(ANALYZED_SHA, existing)

        with patch.object(module, "glab_api", side_effect=fake_glab_api) as mock_api:
            with patch(
                "sys.argv",
                [
                    "post-gitlab-mr-threads.py",
                    "--repo",
                    "group/project",
                    "--mr",
                    "1",
                    "--threads",
                    str(self.threads_file),
                    "--expected-head",
                    ANALYZED_SHA,
                ],
            ):
                with self.assertRaises(SystemExit) as cm:
                    module.main()

        # A dedup skip is not a failure.
        self.assertEqual(cm.exception.code, 0)
        post_calls = [
            call for call in mock_api.call_args_list if call.kwargs.get("method") == "POST"
        ]
        self.assertEqual(post_calls, [])


    def test_second_page_of_discussions_is_read(self):
        module = load_module()
        # `glab api --paginate` concatenates one JSON array per page.
        page1 = json.dumps([make_discussion("d1", "other.py", 10, "someone")])
        page2 = json.dumps([make_discussion("d2", "foo.py", 3, "someone")])
        base = make_glab_api(ANALYZED_SHA)

        def fake(path, method=None, headers=None, input_file=None, paginate=False):
            if "/discussions" in path and method != "POST":
                return page1 + "\n" + page2, ""
            return base(path, method, headers, input_file, paginate)

        with patch.object(module, "glab_api", side_effect=fake) as mock_api:
            with patch(
                "sys.argv",
                [
                    "post-gitlab-mr-threads.py",
                    "--repo", "group/project", "--mr", "1",
                    "--threads", str(self.threads_file),
                    "--expected-head", ANALYZED_SHA,
                ],
            ):
                with self.assertRaises(SystemExit) as cm:
                    module.main()

        # The match lives on page 2: without multi-page decoding it would be posted again.
        self.assertEqual(cm.exception.code, 0)
        self.assertEqual(
            [c for c in mock_api.call_args_list if c.kwargs.get("method") == "POST"], []
        )

    def test_one_failed_thread_makes_the_exit_code_nonzero(self):
        module = load_module()
        self.threads_file.write_text(
            json.dumps(
                [
                    {"path": "foo.py", "line": 3, "body": "nit"},
                    {"path": "bar.py", "line": 9, "body": "nit"},
                ]
            ),
            encoding="utf-8",
        )
        base = make_glab_api(ANALYZED_SHA)
        seen = []

        def fake(path, method=None, headers=None, input_file=None, paginate=False):
            if method == "POST":
                sent = json.loads(Path(input_file).read_text())
                seen.append(sent)
                if sent["position"]["new_path"] == "bar.py":
                    return "", "400 Bad Request: line not part of the diff"
            return base(path, method, headers, input_file, paginate)

        with patch.object(module, "glab_api", side_effect=fake):
            with patch(
                "sys.argv",
                [
                    "post-gitlab-mr-threads.py",
                    "--repo", "group/project", "--mr", "1",
                    "--threads", str(self.threads_file),
                    "--expected-head", ANALYZED_SHA,
                ],
            ):
                with self.assertRaises(SystemExit) as cm:
                    module.main()

        # One posted, one rejected -> partial success is still a failure.
        self.assertNotEqual(cm.exception.code, 0)
        self.assertEqual(len(seen), 2)

    def run_main(self, module):
        with patch(
            "sys.argv",
            [
                "post-gitlab-mr-threads.py",
                "--repo", "group/project", "--mr", "1",
                "--threads", str(self.threads_file),
                "--expected-head", ANALYZED_SHA,
            ],
        ):
            with self.assertRaises(SystemExit) as cm:
                module.main()
        return cm.exception

    def write_threads(self, threads):
        self.threads_file.write_text(json.dumps(threads), encoding="utf-8")

    def test_removed_line_is_posted_on_old_line_without_new_line(self):
        module = load_module()
        self.write_threads([{"path": "foo.py", "old_line": 7, "body": "nit"}])
        sent = []
        with patch.object(module, "glab_api", side_effect=make_echo_glab_api(ANALYZED_SHA, sent)):
            exc = self.run_main(module)

        self.assertEqual(exc.code, 0)
        position = sent[0]["position"]
        self.assertEqual(position["old_line"], 7)
        self.assertNotIn("new_line", position)
        self.assertEqual(position["old_path"], "foo.py")
        self.assertEqual(position["new_path"], "foo.py")

    def test_removed_line_in_a_renamed_file_sends_the_old_path(self):
        module = load_module()
        self.write_threads(
            [{"path": "src/new/foo.py", "old_path": "src/old/foo.py", "old_line": 7, "body": "nit"}]
        )
        sent = []
        with patch.object(module, "glab_api", side_effect=make_echo_glab_api(ANALYZED_SHA, sent)):
            exc = self.run_main(module)

        self.assertEqual(exc.code, 0)
        self.assertEqual(sent[0]["position"]["old_path"], "src/old/foo.py")
        self.assertEqual(sent[0]["position"]["new_path"], "src/new/foo.py")

    def test_removed_line_that_lands_on_an_unchanged_line_is_a_failure(self):
        module = load_module()
        self.write_threads([{"path": "foo.py", "old_line": 7, "body": "nit"}])
        # GitLab answered with both numbers: the note sits on a context line, not the removed one.
        echo = {"old_path": "foo.py", "old_line": 7, "new_line": 8}
        with patch.object(
            module, "glab_api", side_effect=make_echo_glab_api(ANALYZED_SHA, [], echo=echo)
        ):
            exc = self.run_main(module)

        self.assertNotEqual(exc.code, 0)

    def test_thread_on_the_removed_line_is_not_posted_again(self):
        module = load_module()
        self.write_threads([{"path": "foo.py", "old_line": 7, "body": "nit"}])
        sent = []
        existing = [make_old_discussion("d1", "foo.py", 7)]
        with patch.object(
            module, "glab_api", side_effect=make_echo_glab_api(ANALYZED_SHA, sent, existing)
        ):
            exc = self.run_main(module)

        self.assertEqual(exc.code, 0)
        self.assertEqual(sent, [])

    def test_removed_line_that_lands_in_another_file_is_a_failure(self):
        module = load_module()
        self.write_threads(
            [{"path": "src/new/foo.py", "old_path": "src/old/foo.py", "old_line": 7, "body": "nit"}]
        )
        # Right number, right side, but GitLab put the note under the new name.
        echo = {"old_path": "src/new/foo.py", "old_line": 7, "new_line": None}
        with patch.object(
            module, "glab_api", side_effect=make_echo_glab_api(ANALYZED_SHA, [], echo=echo)
        ):
            exc = self.run_main(module)

        self.assertNotEqual(exc.code, 0)

    def test_thread_on_the_removed_line_of_a_renamed_file_is_not_posted_again(self):
        module = load_module()
        self.write_threads(
            [{"path": "src/new/foo.py", "old_path": "src/old/foo.py", "old_line": 7, "body": "nit"}]
        )
        sent = []
        existing = [make_old_discussion("d1", "src/old/foo.py", 7)]
        out = io.StringIO()
        with patch.object(
            module, "glab_api", side_effect=make_echo_glab_api(ANALYZED_SHA, sent, existing)
        ), redirect_stdout(out):
            exc = self.run_main(module)

        self.assertEqual(exc.code, 0)
        self.assertEqual(sent, [])
        self.assertIn("[DUP] foo.py:7 (removed) -> thread d1", out.getvalue())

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
            {"path": "bar.py", "old_path": 5, "old_line": 7, "body": "nit"},
            {"path": "bar.py", "old_path": "", "old_line": 7, "body": "nit"},
        ):
            with self.subTest(bad=bad):
                self.write_threads([{"path": "foo.py", "line": 3, "body": "nit"}, bad])
                sent = []
                with patch.object(
                    module, "glab_api", side_effect=make_echo_glab_api(ANALYZED_SHA, sent)
                ) as mock_api:
                    exc = self.run_main(module)

                self.assertIn("threads[2]", str(exc.code))
                self.assertIn("nothing posted", str(exc.code))
                self.assertEqual(mock_api.call_args_list, [])

    def test_threads_file_that_is_not_a_list_stops_the_run(self):
        module = load_module()
        self.write_threads({"path": "foo.py", "line": 3, "body": "nit"})
        sent = []
        with patch.object(
            module, "glab_api", side_effect=make_echo_glab_api(ANALYZED_SHA, sent)
        ) as mock_api:
            exc = self.run_main(module)

        self.assertIn("JSON list", str(exc.code))
        self.assertIn("nothing posted", str(exc.code))
        self.assertEqual(mock_api.call_args_list, [])

    def test_thread_with_both_line_and_old_line_is_refused(self):
        module = load_module()
        self.write_threads([{"path": "foo.py", "line": 3, "old_line": 7, "body": "nit"}])
        sent = []
        with patch.object(module, "glab_api", side_effect=make_echo_glab_api(ANALYZED_SHA, sent)):
            exc = self.run_main(module)

        self.assertNotEqual(exc.code, 0)
        self.assertEqual(sent, [])

    def test_paginated_call_that_fails_midway_aborts(self):
        module = load_module()
        # Page 1 arrived, page 2 died: stdout is valid JSON but incomplete.
        completed = SimpleNamespace(
            stdout=json.dumps([make_discussion("d1", "foo.py", 3, "me")]),
            stderr="429 Too Many Requests",
            returncode=1,
        )
        with patch.object(module.subprocess, "run", return_value=completed):
            with self.assertRaises(SystemExit) as cm:
                module.glab_api("projects/1/merge_requests/1/discussions", paginate=True)

        # A partial page read as complete is what makes the dedup post duplicates.
        self.assertNotEqual(cm.exception.code, 0)
        self.assertIn("429", str(cm.exception.code))

    def test_unreadable_discussions_abort_instead_of_posting(self):
        module = load_module()
        base = make_glab_api(ANALYZED_SHA)

        def fake(path, method=None, headers=None, input_file=None, paginate=False):
            if "/discussions" in path and method != "POST":
                return "", "401 Unauthorized"       # glab failed: empty stdout
            return base(path, method, headers, input_file, paginate)

        with patch.object(module, "glab_api", side_effect=fake) as mock_api:
            with patch(
                "sys.argv",
                [
                    "post-gitlab-mr-threads.py",
                    "--repo",
                    "group/project",
                    "--mr",
                    "1",
                    "--threads",
                    str(self.threads_file),
                    "--expected-head",
                    ANALYZED_SHA,
                ],
            ):
                with self.assertRaises(SystemExit) as cm:
                    module.main()

        # Can't tell own threads from new lines -> abort, never post blind duplicates.
        self.assertNotEqual(cm.exception.code, 0)
        post_calls = [
            call for call in mock_api.call_args_list if call.kwargs.get("method") == "POST"
        ]
        self.assertEqual(post_calls, [])


class MatchThreadTest(unittest.TestCase):
    def match(self, discussions, path="foo.py", line=3):
        return load_module().match_thread(discussions, path, line)

    def test_no_threads_at_all(self):
        self.assertEqual(self.match([]), ("post", None))

    def test_thread_left_on_an_older_revision_is_not_this_line(self):
        d = {"id": "d1", "notes": [{"position": {"new_path": "foo.py", "new_line": 3, "head_sha": "old"}}]}
        match = load_module().match_thread
        self.assertEqual(match([d], "foo.py", 3, "new", "now"), ("post", None))
        d["notes"][0]["position"]["head_sha"] = "now"
        self.assertEqual(match([d], "foo.py", 3, "new", "now"), ("dup", "d1"))

    def test_own_thread_on_the_line(self):
        d = make_discussion("d1", "foo.py", 3, "me")
        self.assertEqual(self.match([d]), ("dup", "d1"))

    def test_other_authors_thread_blocks_the_line_too(self):
        d = make_discussion("d1", "foo.py", 3, "reviewer")
        self.assertEqual(self.match([d]), ("dup", "d1"))

    def test_thread_without_position_never_matches(self):
        d = make_discussion("d1", "foo.py", 3, "reviewer", position=False)
        self.assertEqual(self.match([d]), ("post", None))

    def test_same_line_other_path(self):
        d = make_discussion("d1", "bar.py", 3, "me")
        self.assertEqual(self.match([d]), ("post", None))

    def test_same_path_other_line(self):
        d = make_discussion("d1", "foo.py", 4, "me")
        self.assertEqual(self.match([d]), ("post", None))

    def match_old(self, discussions, old_path="foo.py", old_line=7):
        return load_module().match_thread(discussions, old_path, old_line, "old")

    def test_removed_line_thread_on_the_same_old_line(self):
        d = make_old_discussion("d1", "foo.py", 7)
        self.assertEqual(self.match_old([d]), ("dup", "d1"))

    def test_new_side_thread_with_that_number_does_not_block_a_removed_line(self):
        d = make_discussion("d1", "foo.py", 7, "me")
        self.assertEqual(self.match_old([d]), ("post", None))

    def test_unchanged_line_thread_does_not_block_a_removed_line(self):
        d = make_old_discussion("d1", "foo.py", 7, new_line=8)
        self.assertEqual(self.match_old([d]), ("post", None))

    def test_removed_line_thread_does_not_block_a_new_side_line(self):
        d = make_old_discussion("d1", "foo.py", 3)
        self.assertEqual(self.match([d]), ("post", None))


if __name__ == "__main__":
    unittest.main()
