"""review-sweep.py: what a PR/MR needs is decided from what was reviewed, not from who typed last."""
import argparse
import contextlib
import importlib.util
import io
import os
import stat
import subprocess
import signal
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "plugins/combined-review/scripts/review-sweep.py"


def load_module():
    spec = importlib.util.spec_from_file_location("review_sweep", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


M = load_module()


def tag(rev=None, full=0):
    """The marker the posting helpers end a thread with; without `rev`, one from plugin 1.26-1.30."""
    return "text\n\n<!-- combined-review v=1 source=codex" + (f" rev={rev} full={full}" if rev else "") + " | note -->"


def pr(**kw):
    base = {"draft": False, "files": 5, "head": "h2", "ball": "mine", "reviewed_sha": None,
            "open_threads": 0, "answered": 0, "commits": [{"sha": "h1", "parents": ["base"]}, {"sha": "h2", "parents": ["h1"]}]}
    return {**base, **kw}


class ClassifyTest(unittest.TestCase):
    def check(self, bucket, steps, **kw):
        got = M.classify(pr(**kw))
        self.assertEqual((got[0], got[2]), (bucket, steps), got[1])

    def test_never_looked(self):
        self.check("review", ["review"])

    def test_draft_and_large_are_held(self):
        self.check("hold", [], draft=True)
        self.check("hold", [], files=M.LARGE + 1)

    def test_new_commits_after_my_review_are_a_delta(self):
        self.check("delta", ["review --since h1"], reviewed_sha="h1")

    def test_delta_rechecks_my_threads_first(self):
        self.check("delta", ["rereview -new", "review --since h1"], reviewed_sha="h1", open_threads=2)

    def test_approval_does_not_cover_commits_pushed_after_it(self):
        self.check("delta", ["review --since h1"], reviewed_sha="h1", ball="done")

    def test_only_merges_of_the_target_after_my_review(self):
        """The target's commits are not the PR's own: the forge leaves them out of its list."""
        commits = [{"sha": "h1", "parents": ["base"]}, {"sha": "h2", "parents": ["h1", "target-tip"]}]
        self.check("merge_only", [], reviewed_sha="h1", commits=commits)
        self.check("rereview", ["rereview"], reviewed_sha="h1", commits=commits, open_threads=1)

    def test_side_branch_merged_after_my_review_is_new_code(self):
        """s1 was committed before the review, so the forge lists it before h1 - it is still unread."""
        commits = [{"sha": "s1", "parents": ["base"]}, {"sha": "h1", "parents": ["base"]},
                   {"sha": "h2", "parents": ["h1", "s1"]}]
        self.check("delta", ["review --since h1"], reviewed_sha="h1", commits=commits)

    def test_commits_reviewed_before_are_not_new_whatever_their_order(self):
        commits = [{"sha": "h2", "parents": ["h1", "target-tip"]}, {"sha": "h1", "parents": ["h0"]},
                   {"sha": "h0", "parents": ["base"]}]  # newest first, as GitLab lists them
        self.check("merge_only", [], reviewed_sha="h1", commits=commits)

    def test_reviewed_head_gone_means_full_review(self):
        self.check("review", ["review"], reviewed_sha="gone")
        self.check("review", ["rereview -new", "review"], reviewed_sha="gone", open_threads=1)

    def test_waiting_on_author(self):
        self.check("waiting", [], ball="author", reviewed_sha="h2", open_threads=3)

    def test_push_while_waiting_on_author_is_still_reviewed(self):
        """GitLab keeps `requested_changes` after a push; unread code is not 'waiting'."""
        self.check("delta", ["rereview -new", "review --since h1"], ball="author", reviewed_sha="h1", open_threads=1)

    def test_reply_while_waiting_is_read(self):
        self.check("rereview", ["rereview"], ball="author", reviewed_sha="h2", open_threads=3, answered=1)

    def test_approved_at_head_is_done_but_listed(self):
        self.check("done", [], ball="done", reviewed_sha="h2")
        self.check("rereview", ["rereview"], ball="done", reviewed_sha="h2", open_threads=1, answered=1)

    def test_rerequested_without_changes(self):
        self.check("rereview", ["rereview"], reviewed_sha="h2", open_threads=1)
        self.check("review", ["review"], reviewed_sha="h2")


def thread(opener, last, sha="h1", at="2026-01-01", resolved=False, body=None):
    """Posted by the plugin after a full review of `sha`, unless `body` says otherwise."""
    return {"isResolved": resolved,
            "first": {"nodes": [{"author": {"login": opener}, "createdAt": at, "originalCommit": {"oid": sha},
                                 "body": tag(sha, 1) if body is None else body}]},
            "last": {"nodes": [{"author": {"login": last}}]}}


class GithubTest(unittest.TestCase):
    PR = {"isDraft": False, "changedFiles": 3, "headRefOid": "h2"}
    COMMITS = [{"sha": "h1", "parents": [{"sha": "base"}]}, {"sha": "h2", "parents": [{"sha": "h1"}]}]

    def norm(self, reviews=(), threads=(), requested=False):
        return M.github_pr("me", self.PR, requested, list(reviews), list(threads), self.COMMITS)

    def test_a_reply_after_a_push_does_not_move_the_reviewed_head(self):
        """Thread opened on h1, author pushed h2, I replied in the thread: h2 is still unreviewed."""
        got = self.norm(threads=[thread("me", "me", sha="h1")])
        self.assertEqual(got["reviewed_sha"], "h1")
        self.assertEqual(M.classify(got)[2], ["rereview -new", "review --since h1"])

    def test_someone_elses_thread_is_not_mine(self):
        got = self.norm(threads=[thread("other", "me")])
        self.assertEqual((got["open_threads"], got["reviewed_sha"]), (0, None))

    def test_changes_requested_at_head_waits_on_author(self):
        got = self.norm(reviews=[{"user": {"login": "me"}, "state": "CHANGES_REQUESTED", "commit_id": "h2",
                                  "submitted_at": "2026-01-02"}], threads=[thread("me", "me", sha="h2")])
        self.assertEqual(M.classify(got)[0], "waiting")

    def test_only_an_approval_is_a_status_that_says_the_code_was_read(self):
        """Request changes and a comment-only review can come after one look at one line."""
        review = {"user": {"login": "me"}, "commit_id": "h2", "submitted_at": "2026-01-05T00:00:00Z", "body": "see line 3"}
        for state, seen in (("APPROVED", "h2"), ("CHANGES_REQUESTED", None), ("COMMENTED", None), ("DISMISSED", None)):
            self.assertEqual(self.norm(reviews=[{**review, "state": state}])["reviewed_sha"], seen, state)

    def test_a_comment_by_hand_on_a_new_push_does_not_make_it_reviewed(self):
        """h1 was reviewed, h2 pushed, one comment typed on h2: everything from h1 is still to be read."""
        by_hand = thread("me", "me", sha="h2", at="2026-01-03", body="and this name is odd")
        got = self.norm(threads=[thread("me", "me", sha="h1"), by_hand])
        self.assertEqual(got["reviewed_sha"], "h1")
        self.assertEqual(M.classify(got)[2], ["rereview -new", "review --since h1"])
        self.assertIsNone(self.norm(threads=[by_hand])["reviewed_sha"])
        self.assertEqual(M.classify(self.norm(threads=[by_hand]))[2], ["rereview -new", "review"])

    def test_threads_of_an_incomplete_review_are_not_a_baseline(self):
        partial = thread("me", "me", sha="h2", at="2026-01-03", body=tag("h2", 0))
        self.assertEqual(self.norm(threads=[thread("me", "me", sha="h1"), partial])["reviewed_sha"], "h1")
        self.assertIsNone(self.norm(threads=[partial])["reviewed_sha"])

    def test_deleted_account_does_not_crash(self):
        t = thread("me", "ghost")
        t["last"]["nodes"][0]["author"] = None
        self.assertEqual(self.norm(threads=[t])["answered"], 1)


class GitlabTest(unittest.TestCase):
    MR = {"draft": False, "changes_count": "1000+", "sha": "h2"}

    def note(self, who, body="x", at="2026-01-02", system=False, **kw):
        return {"author": {"username": who}, "body": body, "created_at": at, "system": system, **kw}

    def test_approval_head_is_the_version_that_existed_then(self):
        versions = [{"head_commit_sha": "h2", "created_at": "2026-01-03"},
                    {"head_commit_sha": "h1", "created_at": "2026-01-01"}]
        discussions = [{"notes": [self.note("me", "approved this merge request", system=True)]}]
        commits = [{"id": "h2", "parent_ids": ["h1"]}, {"id": "h1", "parent_ids": ["a"]}]  # newest first
        got = M.gitlab_mr("me", {**self.MR, "changes_count": "4"}, [], "unapproved", discussions, versions, commits)
        self.assertEqual(got["reviewed_sha"], "h1")
        self.assertEqual(M.classify(got)[2], ["review --since h1"])

    def test_thread_head_is_the_version_of_its_time_not_where_gitlab_moved_it(self):
        versions = [{"head_commit_sha": "h2", "created_at": "2026-01-03"},
                    {"head_commit_sha": "h1", "created_at": "2026-01-01"}]
        mine = self.note("me", tag(), resolvable=True, resolved=False, position={"head_sha": "h2"})  # written 01-02
        got = M.gitlab_mr("me", {**self.MR, "changes_count": "4"}, [], "unreviewed", [{"notes": [mine]}], versions, [])
        self.assertEqual(got["reviewed_sha"], "h1")
        # submitted after the push to h2 but written on h1, where its changed line kept it
        late = self.note("me", tag(), at="2026-01-04", resolvable=True, resolved=False, position={"head_sha": "h1"})
        got = M.gitlab_mr("me", {**self.MR, "changes_count": "4"}, [], "unreviewed", [{"notes": [late]}], versions, [])
        self.assertEqual(got["reviewed_sha"], "h1")
        # no version that old: the position is all there is
        got = M.gitlab_mr("me", {**self.MR, "changes_count": "4"}, [], "unreviewed", [{"notes": [mine]}], versions[:1], [])
        self.assertEqual(got["reviewed_sha"], "h2")

    def test_marker_names_the_revision_and_a_comment_by_hand_moves_nothing(self):
        versions = [{"head_commit_sha": "h2", "created_at": "2026-01-03"}, {"head_commit_sha": "h1", "created_at": "2026-01-01"}]
        on = lambda body, at: {"notes": [self.note("me", body, at, resolvable=True, resolved=True, position={"head_sha": "h2"})]}
        for body in ("typed by hand", tag("h2", 0)):
            got = M.gitlab_mr("me", {**self.MR, "changes_count": "4"}, [], "unreviewed",
                              [on(tag("h1", 1), "2026-01-02"), on(body, "2026-01-04")], versions, [])
            self.assertEqual(got["reviewed_sha"], "h1", body)

    def test_requested_changes_waits_and_counts_replies(self):
        mine = self.note("me", tag("h2", 1), resolvable=True, resolved=False, position={"head_sha": "h2"})
        discussions = [{"notes": [mine, self.note("author")]}]
        got = M.gitlab_mr("me", {**self.MR, "changes_count": "4"}, [], "requested_changes", discussions, [], [])
        self.assertEqual((got["ball"], got["open_threads"], got["answered"]), ("author", 1, 1))

    def test_approved_mrs_are_swept_and_an_ignored_filter_adds_nothing(self):
        """!1 lists me as reviewer, !2 I approved after leaving its reviewers, !3 is someone else's MR
        that a GitLab ignoring approved_by_usernames lists anyway."""
        mr = lambda iid: {"iid": iid, "author": {"username": "author"}}
        lists = {"reviewer_username=me": [mr(1)], "approved_by_usernames[]=me": [mr(1), mr(2), mr(3)]}
        approvals = {1: [], 2: ["me"], 3: ["other"]}

        def sh(cmd):
            path = cmd[-1]
            if path == "user":
                return '{"username": "me"}'
            iid = int(path.split("/merge_requests/")[1].split("/")[0])
            if path.endswith("/approvals"):
                return M.json.dumps({"approved_by": [{"user": {"username": u}} for u in approvals[iid]]})
            if path.endswith("/reviewers"):
                return "[]"
            return M.json.dumps({**self.MR, "changes_count": "4", "iid": iid, "title": "t", "author": {"username": "author"},
                                 "web_url": "u", "updated_at": "2026-01-01"})

        pages = lambda path: next((v for k, v in lists.items() if path.endswith(k)), [])
        with mock.patch.object(M, "sh", sh), mock.patch.object(M, "glab_pages", pages):
            self.assertEqual([meta["number"] for meta, _ in M.gitlab_plan("g/p")], [1, 2])

    def test_changes_count_with_a_plus_is_large(self):
        got = M.gitlab_mr("me", self.MR, [], "unreviewed", [], [], [])
        self.assertEqual(M.classify(got)[0], "hold")


class BaselineTest(unittest.TestCase):
    """The rule itself: threads are (created, body, revision it was written on), approvals (time, revision)."""

    def shas(self, threads=(), approvals=()):
        return [sha for sha, _ in M.baselines(list(threads), list(approvals))]

    def test_newest_of_full_reviews_and_approvals_by_time_not_by_text(self):
        """'...:00Z' sorts after '...:00.405Z' as text although it is earlier."""
        self.assertEqual(self.shas([("2026-01-01T10:00:00Z", tag("aa", 1), "aa")], [("2026-01-01T10:00:00.405Z", "bb")]), ["bb", "aa"])
        self.assertEqual(self.shas([("2026-01-02T10:00:00Z", tag("aa", 1), "aa")], [("2026-01-01T10:00:00Z", "bb")]), ["aa", "bb"])

    def test_threads_from_before_the_revision_was_written_down_are_the_last_resort(self):
        old = ("2026-01-05T00:00:00Z", tag(), "cc")
        self.assertEqual(self.shas([old, ("2026-01-01T00:00:00Z", tag("aa", 1), "aa")]), ["aa"])
        self.assertEqual(M.baselines([old, ("2026-01-06T00:00:00Z", "by hand", "dd"), ("2026-01-07T00:00:00Z", tag("ee", 0), "ee")], []),
                         [("cc", M.UNKNOWN)])
        self.assertEqual(self.shas([("2026-01-05T00:00:00Z", tag(), None)]), [])

    def test_a_marker_rewritten_to_a_later_head_is_not_a_review(self):
        """Whoever may edit my comment may rewrite its marker: only the revision the forge recorded counts."""
        self.assertEqual(self.shas([("2026-01-01T00:00:00Z", tag("bb", 1), "aa")]), [])
        self.assertEqual(self.shas([("2026-01-01T00:00:00Z", tag("bb", 1), None)]), [])
        self.assertEqual(self.shas([("2026-01-01T00:00:00Z", tag("aabb", 1), "aabbccdd")]), ["aabbccdd"])  # a short rev
        # and on a real MR: written on h1, the author pushed h2 and rewrote the marker to it
        versions = [{"head_commit_sha": "h2", "created_at": "2026-01-03"}, {"head_commit_sha": "h1", "created_at": "2026-01-01"}]
        note = {"author": {"username": "me"}, "system": False, "body": tag("h2", 1), "created_at": "2026-01-02",
                "resolvable": True, "position": {"head_sha": "h2"}}
        self.assertEqual(M.gitlab_baselines("me", [{"notes": [note]}], versions), [])
        first = {"body": tag("h2", 1), "author": {"login": "me"}, "createdAt": "2026-01-02", "originalCommit": {"oid": "h1"}}
        self.assertEqual(M.github_baselines("me", [], [{"first": {"nodes": [first]}}]), [])

    def test_an_approval_of_someone_else_is_not_mine(self):
        review = {"user": {"login": "other"}, "state": "APPROVED", "submitted_at": "2026-01-02T00:00:00Z", "commit_id": "h2"}
        self.assertEqual(M.github_baselines("me", [review], []), [])
        self.assertEqual(M.github_baselines("other", [review], []), [("h2", "your approval")])
        note = {"author": {"username": "other"}, "system": True, "body": "approved this merge request", "created_at": "2026-01-02"}
        versions = [{"head_commit_sha": "h2", "created_at": "2026-01-01"}]
        self.assertEqual(M.gitlab_baselines("me", [{"notes": [note]}], versions), [])
        self.assertEqual(M.gitlab_baselines("other", [{"notes": [note]}], versions), [("h2", "your approval")])

    def test_the_plan_names_a_baseline_of_unknown_completeness(self):
        old = {"body": tag(), "author": {"login": "me"}, "createdAt": "2026-01-02", "originalCommit": {"oid": "h1"}}
        thread = {"isResolved": True, "first": {"nodes": [old]}, "last": {"nodes": [old]}}
        pr = {"isDraft": False, "changedFiles": 1, "headRefOid": "h2"}
        commits = [{"sha": "h1", "parents": []}, {"sha": "h2", "parents": [{"sha": "h1"}]}]
        got = M.github_pr("me", pr, False, [], [thread], commits)
        self.assertEqual((got["reviewed_sha"], got["unknown"]), ("h1", True))
        bucket, detail, _ = M.classify(got)
        self.assertEqual(bucket, "delta")
        self.assertIn("baseline: " + M.UNKNOWN, M.noted(got, bucket, detail))
        self.assertEqual(M.noted({**got, "unknown": False}, bucket, detail), detail)
        self.assertEqual(M.noted(got, "review", ""), "")  # a full review follows: nothing to warn about
        full = {**old, "body": tag("h1", 1)}
        got = M.github_pr("me", pr, False, [], [{**thread, "first": {"nodes": [full]}}], commits)
        self.assertFalse(got["unknown"])

    def test_in_clone_asks_git(self):
        with tempfile.TemporaryDirectory() as d:
            env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
            for cmd in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "c"]):
                subprocess.run(["git", "-C", d, *cmd], env=env, check=True, capture_output=True)
            here = os.getcwd()
            os.chdir(d)
            try:
                self.assertTrue(M.in_clone("HEAD"))
                self.assertFalse(M.in_clone("f" * 40))
            finally:
                os.chdir(here)

    def test_a_person_quoting_a_marker_did_not_review(self):
        for lead in ("> ", "see ", "`"):
            for rev in ((), ("ff", 1)):
                quoted = "what is this?\n\n" + lead + tag(*rev).split("\n\n")[1]
                self.assertEqual(self.shas([("2026-01-05T00:00:00Z", quoted, "cc")]), [], quoted)

    def printed(self, found, present):
        out = io.StringIO()
        with mock.patch.object(M, "detect", return_value=("github", "h", "o/r")), \
                mock.patch.object(M, "gh_json", return_value={"login": "me"}), \
                mock.patch.object(M, "gh_pages", return_value=[]), mock.patch.object(M, "github_threads", return_value=[]), \
                mock.patch.object(M, "baselines", return_value=found), \
                mock.patch.object(M, "in_clone", side_effect=lambda sha: sha in present), contextlib.redirect_stdout(out):
            M.baseline(argparse.Namespace(number=7, forge=None, repo=None))
        return out.getvalue().strip().splitlines()

    def test_a_revision_that_left_the_clone_gives_way_to_the_next(self):
        lines = self.printed([("aa", "a full review"), ("bb", "your approval")], {"bb"})
        self.assertIn("aa", lines[0])
        self.assertEqual(lines[-1], "baseline: bb (your approval)")
        self.assertTrue(self.printed([("aa", "a full review")], set())[-1].startswith("baseline: none"))
        self.assertTrue(self.printed([], set())[-1].startswith("baseline: none"))


class BaselineFromTheForgeTest(unittest.TestCase):
    """The subcommand end to end; the stub forge returns only the comment fields the query asked for."""

    def baseline(self, forge, answer):
        out = io.StringIO()
        with mock.patch.object(M, "detect", return_value=(forge, "h", "o/r")), mock.patch.object(M, "sh", side_effect=answer), \
                mock.patch.object(M, "in_clone", return_value=True), contextlib.redirect_stdout(out):
            M.baseline(argparse.Namespace(number=7, forge=None, repo=None))
        return out.getvalue().strip()

    def test_github(self):
        def answer(cmd):
            if "graphql" not in cmd:
                return M.json.dumps({"login": "me"} if cmd[-1] == "user" else [[]])
            asked = next(a for a in cmd if a.startswith("query=")).split("first:comments", 1)[1].split("last:comments")[0]
            first = {"body": tag("aa", 1), "author": {"login": "me"}, "createdAt": "2026-01-01T00:00:00Z", "originalCommit": {"oid": "aa"}}
            node = {"isResolved": True, "first": {"nodes": [{k: v for k, v in first.items() if k in asked}]},
                    "last": {"nodes": [{"author": {"login": "me"}}]}}
            return M.json.dumps({"data": {"repository": {"pullRequest": {"reviewThreads": {
                "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": [node]}}}}})
        self.assertEqual(self.baseline("github", answer), "baseline: aa (a full review)")

    def test_gitlab(self):
        def answer(cmd):
            if cmd[-1] == "user":
                return '{"username": "me"}'
            if not cmd[-1].endswith("&page=1"):
                return "[]"
            note = {"author": {"username": "me"}, "body": tag("aa", 1), "created_at": "2026-01-02T00:00:00Z", "system": False,
                    "resolvable": True, "position": {"head_sha": "aa"}}
            return M.json.dumps([{"notes": [note]}] if "/discussions" in cmd[-1] else
                                [{"head_commit_sha": "aa", "created_at": "2026-01-01T00:00:00Z"}])
        self.assertEqual(self.baseline("gitlab", answer), "baseline: aa (a full review)")

    def test_repo_names_the_project_when_it_is_not_origins(self):
        asked = []

        def answer(cmd):
            asked.append(cmd[-1])
            return '{"username": "me"}' if cmd[-1] == "user" else "[]"
        out = io.StringIO()
        with mock.patch.object(M, "detect", return_value=("gitlab", "h", "o/r")), mock.patch.object(M, "sh", side_effect=answer), \
                contextlib.redirect_stdout(out):
            M.baseline(argparse.Namespace(number=7, forge=None, repo="g/other"))
        paths = [p for p in asked if p != "user"]
        self.assertTrue(paths and all(p.startswith("projects/g%2Fother/merge_requests/7/") for p in paths), paths)
        self.assertTrue(out.getvalue().startswith("baseline: none"), out.getvalue())


class RunTest(unittest.TestCase):
    def run_with(self, script):
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d) / "claude"
            fake.write_text(f"#!/bin/sh\n{script}\n")
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            item = {"number": 7, "ref": "7", "head": "h", "steps": ["/combined-review:review 7"]}
            return M.run_item(item, Path(d), 20, str(fake))["results"][0]["status"]

    def test_report_on_stdout_is_ok(self):
        self.assertEqual(self.run_with('echo "## Code Review"'), "ok")

    def test_crash_is_not_no_findings(self):
        self.assertTrue(self.run_with("echo partial; exit 3").startswith("failed"))

    def test_pane_command_quotes_what_the_forge_sent(self):
        item = {"url": "https://x/1'; rm -rf ~ #", "steps": ["/combined-review:rereview !1", "/combined-review:review !1 --since ab"]}
        cmd = M.pane_command(item)
        self.assertIn(item["url"] + ";", M.shlex.split(cmd))  # one token: the quote in it closed nothing
        self.assertTrue(cmd.endswith("claude '/combined-review:rereview !1'"))
        self.assertIn("then: /combined-review:review !1 --since ab", cmd)

    def test_exit_zero_without_a_report_is_not_a_review(self):
        self.assertTrue(self.run_with('echo "Cannot check out pr/7 - stopping."').startswith("failed"))

    def test_empty_output_is_not_no_findings(self):
        self.assertTrue(self.run_with("exit 0").startswith("failed"))

    def test_timeout_kills_what_the_session_started(self):
        with tempfile.TemporaryDirectory() as d:
            marker = Path(d) / "survived"
            fake = Path(d) / "claude"
            fake.write_text(f"#!/bin/sh\n(sleep 2; touch {marker}) &\nsleep 30\n")
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            item = {"number": 7, "ref": "7", "head": "h", "steps": ["/combined-review:review 7"]}
            status = M.run_item(item, Path(d), 1, str(fake))["results"][0]["status"]
            time.sleep(2.5)
            self.assertTrue(status.startswith("failed (no result"))
            self.assertFalse(marker.exists())

    def test_timeout_kills_a_process_group_the_session_started(self):
        # the second vendor runs in its own session (vendor-run.py): killing the session's group misses it
        with tempfile.TemporaryDirectory() as d:
            started, marker = Path(d) / "started", Path(d) / "survived"
            fake = Path(d) / "claude"
            spawn = (f"import subprocess; subprocess.Popen(['sh', '-c', 'touch {started}; sleep 2; touch {marker}'],"
                     f" start_new_session=True).wait()")
            fake.write_text(f"#!/bin/sh\n{sys.executable} -c \"{spawn}\"\nsleep 30\n")
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            item = {"number": 7, "ref": "7", "head": "h", "steps": ["/combined-review:review 7"]}
            status = M.run_item(item, Path(d), 1, str(fake))["results"][0]["status"]
            time.sleep(2.5)
            self.assertTrue(status.startswith("failed (no result"))
            self.assertTrue(started.exists())
            self.assertFalse(marker.exists())

    def test_no_ps_still_kills_the_session(self):
        failed = mock.Mock(returncode=1, stdout="", stderr="ps: denied")
        for broken in ({"side_effect": FileNotFoundError("ps")}, {"return_value": failed}):
            proc = subprocess.Popen(["sleep", "30"], start_new_session=True)
            try:
                with mock.patch.object(M.subprocess, "run", **broken):
                    M.kill_tree(proc)
                self.assertEqual(proc.returncode, -signal.SIGKILL)
            finally:
                if proc.poll() is None:
                    proc.kill()

    def test_kill_lists_again_until_no_new_group_appears(self):
        # a group that shows up only on the second listing (a fork under way at the stop) is killed too
        listings = iter([{11}, {11, 22}, {11, 22}])
        calls = []
        proc = mock.Mock(pid=7)
        with mock.patch.object(M, "descendant_groups", side_effect=lambda pid: next(listings)), \
                mock.patch.object(M.os, "killpg", side_effect=lambda g, sig: calls.append((g, sig))):
            M.kill_tree(proc)
        killed = {g for g, sig in calls if sig == signal.SIGKILL}
        self.assertEqual(killed, {7, 11, 22})
        self.assertIn((22, signal.SIGSTOP), calls)
        first_kill = next(i for i, c in enumerate(calls) if c[1] == signal.SIGKILL)
        self.assertTrue(all(sig == signal.SIGSTOP for _, sig in calls[:first_kill]))

    def test_stopped_sweep_starts_no_further_step(self):
        M.STOP.set()
        try:
            self.assertEqual(M.run_item({"number": 7, "ref": "7", "head": "h", "steps": ["/combined-review:review 7"]},
                                        Path("/nonexistent"), 1, "/nonexistent/claude")["results"], [])
        finally:
            M.STOP.clear()


class EncodingTest(unittest.TestCase):
    def test_forge_output_is_utf8_under_a_cp1251_locale(self):
        """Windows without UTF-8 mode: 'И' is D0 98 in UTF-8, and 0x98 is undefined in cp1251."""
        cmd = [sys.executable, "-c", "import sys; sys.stdout.buffer.write('Иә'.encode())"]
        with mock.patch("locale.getencoding", return_value="cp1251", create=True), \
             mock.patch("locale.getpreferredencoding", return_value="cp1251"):
            self.assertEqual(M.sh(cmd), "Иә")


if __name__ == "__main__":
    unittest.main()
