"""set-review-status.py: the status follows your own threads; anything unclear sets nothing."""
import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/combined-review/scripts"
spec = importlib.util.spec_from_file_location("set_review_status", SCRIPTS / "set-review-status.py")
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)


def facts(**kw):
    base = {"forge": "gitlab", "open": True, "draft": False, "own": False, "reviewer": True, "threads": 0,
            "open_ids": [], "late_ids": [], "foreign_ids": [], "state": "unreviewed", "approved_head": None, "head": "h1",
            "head_now": "h1", "review": "clean", "hold": []}
    return {**base, **kw}


class DecideTest(unittest.TestCase):
    def action(self, **kw):
        return M.decide(facts(**kw))[0]

    def test_clean_review_without_threads_approves(self):
        self.assertEqual(self.action(), "approve")

    def test_open_thread_requests_changes_whatever_the_review_says(self):
        for review in ("clean", "findings", "incomplete"):
            self.assertEqual(self.action(open_ids=["a"], threads=1, review=review), "request_changes")

    def test_never_on_own_closed_draft_or_not_reviewed_pr(self):
        for kw in ({"own": True}, {"open": False}, {"reviewer": False}, {"draft": True}):
            self.assertIsNone(self.action(**kw))
            self.assertIsNone(self.action(open_ids=["a"], **kw))

    def test_no_approve_without_a_clean_complete_review_of_this_head(self):
        self.assertIsNone(self.action(review="findings"))
        self.assertIsNone(self.action(review="incomplete"))
        self.assertIsNone(self.action(head_now="h2"))

    def test_thread_resolved_by_someone_else_holds_the_approve(self):
        action, reason = M.decide(facts(foreign_ids=["t9"], threads=1))
        self.assertIsNone(action)
        self.assertIn("t9", reason)

    def test_held_threads_neither_block_nor_approve(self):
        self.assertIsNone(self.action(open_ids=["a", "b"], hold=["a", "b"], threads=2))
        self.assertEqual(self.action(open_ids=["a", "b"], hold=["a"], threads=2), "request_changes")

    def test_nothing_is_sent_twice(self):
        self.assertIsNone(self.action(open_ids=["a"], threads=1, state="requested_changes"))
        self.assertIsNone(self.action(state="approved"))
        self.assertIsNone(self.action(forge="github", state="approved", approved_head="h1"))
        self.assertEqual(self.action(forge="github", state="approved", approved_head="h0"), "approve")

    def test_standing_approval_of_this_head_is_not_taken_back(self):
        self.assertIsNone(self.action(state="approved", open_ids=["a"], threads=1))
        # a thread newer than the approval was not approved over
        self.assertEqual(self.action(state="approved", open_ids=["a", "b"], late_ids=["b"], threads=2), "request_changes")
        self.assertIsNone(self.action(state="approved", open_ids=["a", "b"], late_ids=["b"], hold=["b"], threads=2))
        self.assertIsNone(self.action(forge="github", state="approved", approved_head="h1", open_ids=["a"], threads=1))
        # approved an older commit, new threads since: the approval no longer covers the head
        self.assertEqual(self.action(forge="github", state="approved", approved_head="h0", open_ids=["a"], threads=1),
                         "request_changes")

    def test_request_changes_set_by_hand_is_not_lifted(self):
        self.assertIsNone(self.action(state="requested_changes", threads=0))
        self.assertEqual(self.action(state="requested_changes", threads=2), "approve")

    def test_github_incomplete_review_still_asks_for_changes_and_never_approves(self):
        # one new picture makes a review incomplete; the open threads are real all the same
        self.assertEqual(self.action(forge="github", open_ids=["a"], threads=1, review="incomplete"), "request_changes")
        self.assertIsNone(self.action(forge="github", review="incomplete"))


class GitlabTest(unittest.TestCase):
    def facts(self, me="me", reviewers=("me",), approved=(), author="dev", **mr):
        note = lambda who, **kw: {"author": {"username": who}, "resolvable": True, "created_at": "2026-01-05T00:00:00Z", **kw}
        discussions = [
            {"id": "open", "notes": [note("me")]},
            {"id": "old", "notes": [note("me", created_at="2026-01-01T00:00:00Z")]},
            {"id": "sys", "notes": [{"author": {"username": "me"}, "system": True, "created_at": "2026-01-03T00:00:00.000Z",
                                      "body": "approved this merge request"}]},
            {"id": "mine-closed", "notes": [note("me", resolved=True, resolved_by={"username": "me"})]},
            {"id": "author-closed", "notes": [note("me", resolved=True, resolved_by={"username": "dev"})]},
            {"id": "theirs", "notes": [note("bot")]},
            {"id": "plain", "notes": [{"author": {"username": "me"}, "resolvable": False}]},
        ]
        answers = {"user": {"username": me},
                   "reviewers": [{"user": {"username": r}, "state": "unreviewed"} for r in reviewers],
                   "approvals": {"approved_by": [{"user": {"username": a}} for a in approved]},
                   "merge_requests/7": {"state": "opened", "draft": False, "author": {"username": author}, "sha": "h1", **mr}}
        sh = lambda cmd: json.dumps(next(v for k, v in answers.items() if cmd[-1].endswith(k)))
        with mock.patch.object(M.S, "sh", sh), mock.patch.object(M.S, "glab_pages", lambda path: discussions):
            return M.gitlab_facts("g/p", 7)

    def test_facts_count_only_your_resolvable_threads(self):
        f = self.facts()
        self.assertEqual((f["open_ids"], f["foreign_ids"], f["threads"]), (["open", "old"], ["author-closed"], 4))
        self.assertEqual(f["late_ids"], ["open"])  # "old" was there when the approval was given
        self.assertTrue(f["reviewer"] and f["open"] and not f["own"] and not f["draft"])
        self.assertEqual(f["state"], "unreviewed")
        self.assertTrue(self.facts(draft=True)["draft"])
        self.assertFalse(self.facts(state="merged")["open"])

    def test_facts_tell_reviewer_author_and_approval(self):
        self.assertFalse(self.facts(reviewers=("other",))["reviewer"])
        self.assertTrue(self.facts(author="me")["own"])
        self.assertEqual(self.facts(approved=("me",))["state"], "approved")
        self.assertEqual(self.facts(approved=("other",))["state"], "unreviewed")

    def test_approve_pins_the_head_and_sends_nothing_else(self):
        calls = []
        f = {"base": "projects/g%2Fp/merge_requests/7", "repo": "g/p", "n": 7, "head": "h1", "state": "requested_changes"}
        with mock.patch.object(M, "run", lambda cmd, stdin=None: calls.append(cmd) or (0, "{}", "")):
            self.assertIsNone(M.gitlab_set(f, "approve", ""))
        self.assertEqual(len(calls), 1)
        self.assertIn("sha=h1", calls[0])
        self.assertTrue(calls[0][-3].endswith("/approve"))

    def test_refused_approve_is_an_error(self):
        f = {"base": "b", "repo": "g/p", "n": 7, "head": "h1", "state": "unreviewed"}
        with mock.patch.object(M, "run", lambda cmd, stdin=None: (1, "", "409 Conflict")):
            self.assertIn("409", M.gitlab_set(f, "approve", ""))

    def test_request_changes_is_the_right_mutation_and_its_errors_count(self):
        sent = []
        f = {"base": "b", "repo": "g/p", "n": 7, "head": "h1", "state": "unreviewed"}

        def run(answer):
            return lambda cmd, stdin=None: sent.append(stdin) or (0, json.dumps(answer), "")
        with mock.patch.object(M, "run", run({"data": {"mergeRequestRequestChanges": {"errors": []}}})):
            self.assertIsNone(M.gitlab_set(f, "request_changes", ""))
        self.assertIn('mergeRequestRequestChanges(input: {projectPath: \\"g/p\\", iid: \\"7\\"})', sent[0])
        with mock.patch.object(M, "run", run({"data": {"mergeRequestRequestChanges": {"errors": ["Reviewer not found"]}}})):
            self.assertIn("Reviewer not found", M.gitlab_set(f, "request_changes", ""))
        with mock.patch.object(M, "run", run({"errors": [{"message": "no such field"}]})):
            self.assertIn("no such field", M.gitlab_set(f, "request_changes", ""))


class GithubTest(unittest.TestCase):
    def facts(self, reviews, pr=None):
        thread = lambda tid, who, resolved=False, by=None: {
            "id": tid, "isResolved": resolved, "resolvedBy": {"login": by} if by else None,
            "comments": {"nodes": [{"author": {"login": who}, "createdAt": "2026-01-05T00:00:00Z"}]}}
        threads = [thread("open", "me"), thread("own-closed", "me", True, "me"),
                   thread("author-closed", "me", True, "dev"), thread("theirs", "bot")]
        pr = {"state": "open", "draft": False, "user": {"login": "dev"}, "head": {"sha": "h2"},
              "requested_reviewers": [], **(pr or {})}
        gh_json = lambda *a: {"login": "me"} if a[-1] == "user" else pr
        with mock.patch.object(M.S, "gh_json", gh_json), mock.patch.object(M.S, "gh_pages", lambda path: reviews), \
                mock.patch.object(M, "github_threads", lambda repo, n: threads):
            return M.github_facts("o/r", 3)

    def test_facts_take_your_newest_review_with_a_status(self):
        review = lambda who, state, sha, at="2026-01-03T00:00:00Z": {
            "user": {"login": who}, "state": state, "commit_id": sha, "submitted_at": at}
        f = self.facts([review("me", "CHANGES_REQUESTED", "h1"), review("dev", "APPROVED", "h2"),
                        review("me", "APPROVED", "h2"), review("me", "COMMENTED", "h2")])
        self.assertEqual((f["state"], f["approved_head"], f["head_now"]), ("approved", "h2", "h2"))
        self.assertEqual((f["open_ids"], f["foreign_ids"], f["threads"]), (["open"], ["author-closed"], 3))
        self.assertEqual(f["late_ids"], ["open"])
        self.assertEqual(self.facts([review("me", "APPROVED", "h2", "2026-01-09T00:00:00Z")])["late_ids"], [])
        self.assertTrue(self.facts([], {"draft": True})["draft"])
        self.assertFalse(self.facts([], {"state": "closed"})["open"])
        self.assertFalse(self.facts([])["own"])
        self.assertEqual(self.facts([review("me", "APPROVED", "h1"), review("me", "CHANGES_REQUESTED", "h2")])["state"],
                         "requested_changes")
        self.assertEqual(self.facts([review("me", "APPROVED", "h1"), review("me", "DISMISSED", "h1")])["state"], "none")

    def test_own_pr_and_review_events(self):
        self.assertTrue(self.facts([], {"user": {"login": "me"}})["own"])
        calls = []
        f = {"base": "repos/o/r/pulls/3", "head": "h2"}
        with mock.patch.object(M, "run", lambda cmd, stdin=None: calls.append(cmd) or (0, "{}", "")):
            M.github_set(f, "approve", "x")
            M.github_set(f, "request_changes", "2 open")
        with mock.patch.object(M, "run", lambda cmd, stdin=None: (1, "", "422")):
            self.assertIn("422", M.github_set(f, "approve", "x"))
        self.assertIn("event=APPROVE", calls[0])
        self.assertNotIn("body=x", calls[0])
        self.assertEqual(calls[1][-6:], ["-f", "event=REQUEST_CHANGES", "-f", "commit_id=h2", "-f", "body=2 open"])


class MainTest(unittest.TestCase):
    base = {k: v for k, v in facts().items() if k not in ("head", "review", "hold")}

    def main(self, argv=(), f=None, set_result=None, after=None, config="---\nstatus: on\n---\n", review="clean", head="h1"):
        f = dict(f or self.base)
        writes, out = [], io.StringIO()
        reads = iter([dict(f), {**f, "state": "approved", **(after or {})}])

        def setter(facts_, action, body):
            writes.append((action, facts_["head"]))
            return set_result
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(M.S, "detect", lambda forge: ("gitlab", "host", "g/p")), \
                mock.patch.object(M, "gitlab_facts", lambda repo, n: next(reads)), \
                mock.patch.object(M, "gitlab_set", setter), contextlib.redirect_stdout(out):
            cfg = Path(tmp) / "cfg.md"
            if config is not None:
                cfg.write_text(config)
            argv = ["x", "7", "--head", head, "--review", review, "--user-config", str(cfg), *argv]
            with mock.patch.object(sys, "argv", argv):
                try:
                    M.main()
                    code = 0
                except SystemExit as e:
                    code = e.code
        return writes, out.getvalue(), code

    def test_dry_run_writes_nothing(self):
        writes, out, code = self.main(["--dry-run"])
        self.assertEqual((writes, code), ([], 0))
        self.assertIn("would set: approve", out)

    def test_writes_and_passes_the_reviewed_head(self):
        writes, out, code = self.main()
        self.assertEqual((writes, code), ([("approve", "h1")], 0))
        self.assertIn("set: approve", out)

    def test_review_and_head_arguments_reach_the_decision(self):
        self.assertEqual(self.main(review="findings")[0], [])
        self.assertEqual(self.main(review="incomplete")[0], [])
        self.assertEqual(self.main(head="h0")[0], [])

    def test_nothing_is_written_unless_the_user_config_says_on(self):
        for config in (None, "---\nstatus: off\n---\n", "---\nfeedback: on\n---\nstatus: on\n", "status: on\n"):
            writes, out, code = self.main(config=config)
            self.assertEqual((writes, code), ([], 0), config)
            self.assertIn("none:", out)

    def test_hold_is_trimmed_and_an_unknown_id_is_an_error(self):
        f = {**self.base, "open_ids": ["a", "b"], "threads": 2}
        self.assertEqual(self.main(["--hold", "a, b"], f)[0], [])
        self.assertEqual(self.main(["--hold", "a"], f)[0], [("request_changes", "h1")])
        writes, _, code = self.main(["--hold", "a,bb"], f)
        self.assertEqual(writes, [])
        self.assertIn("bb", str(code))

    def test_write_error_and_wrong_read_back_fail(self):
        self.assertIn("refused", str(self.main(set_result="approve refused: 409")[2]))
        self.assertIn("does not show", str(self.main(after={"state": "unreviewed"})[2]))
        self.assertIn("not approved", str(self.main(after={"approved_head": "h1", "head_now": "h2"})[2]))


class SweepTest(unittest.TestCase):
    def test_every_sweep_step_carries_the_no_status_flag(self):
        meta = {"number": 5, "title": "t", "author": {"login": "dev"}, "url": "u", "updatedAt": "2026-01-01T00:00:00Z"}
        pr = {"draft": False, "files": 3, "head": "h2", "ball": "mine", "reviewed_sha": "h1", "open_threads": 2,
              "answered": 0, "commits": [{"sha": "h1", "parents": ["b"]}, {"sha": "h2", "parents": ["h1"]}]}
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(M.S, "detect", lambda forge: ("gitlab", "host", "g/p")), \
                mock.patch.object(M.S, "me_ok", lambda forge: True), \
                mock.patch.object(M.S, "gitlab_plan", lambda repo: [(meta, pr)]):
            out = Path(tmp) / "plan.json"
            M.S.plan(mock.Mock(forge=None, out=str(out)))
            steps = json.loads(out.read_text())["items"][0]["steps"]
        self.assertEqual(steps, ["/combined-review:rereview !5 -new -status", "/combined-review:review !5 --since h1 -status"])


if __name__ == "__main__":
    unittest.main()
