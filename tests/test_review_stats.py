import importlib.util
import io
import json
import re
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins" / "combined-review" / "scripts"
SHA = "a" * 40


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stats = load("review-stats")
GITLAB, GITHUB = load("post-gitlab-mr-threads"), load("post-github-pr-threads")
HELPERS = [GITLAB, GITHUB]
SINCE = stats.sweep.ts("2026-03-01T00:00:00+00:00")


def mark(source, severity, cls=None):
    return "\n\n" + GITLAB.marker({"source": source, "severity": severity, **({"class": cls} if cls else {})})


class MarkerRoundTripTest(unittest.TestCase):
    def test_what_the_helpers_write_the_collector_reads(self):
        for h in HELPERS:
            body = h.final_body({"body": "Bug here", "source": "code-reviewer", "severity": "critical"})
            self.assertTrue(body.startswith("Bug here\n\n"), h.__name__)
            self.assertEqual(stats.parse_marker(body), {"source": "code-reviewer", "severity": "critical"})

    def test_class_travels_in_the_marker_and_opens_its_own_breakdown(self):
        for h in HELPERS:
            body = h.final_body({"body": "x", "source": "code-reviewer", "severity": "finding", "class": "dead-flag"})
            self.assertEqual(stats.parse_marker(body), {"source": "code-reviewer", "severity": "finding", "class": "dead-flag"})
            self.assertEqual(stats.parse_marker(h.final_body({"body": "x", "class": "Dead Flag"})), {})
        counted = [stats.thread(1, "a" + mark("code-reviewer", "finding", "dead-flag"), "2026-03-02T10:00:00Z", "rev", False, []),
                   stats.thread(1, "b" + mark("code-reviewer", "finding"), "2026-03-02T10:00:00Z", "rev", False, [])]
        self.assertEqual(sorted(stats.aggregate(counted)["by_class"]), ["dead-flag", "unclassified"])

    def test_entry_without_source_is_still_marked(self):
        for h in HELPERS:
            self.assertEqual(stats.parse_marker(h.final_body({"body": "x"})), {})

    def test_value_that_is_not_one_name_is_left_out_not_reshaped(self):
        for h in HELPERS:
            for bad in ("a --> b severity=fake", "code-reviewer, codex", "[source: codex]", "Critical",
                        "combined-review:code-reviewer", "a--b", "кодекс", "", 7):
                body = h.final_body({"body": "x", "source": bad, "severity": "test"})
                self.assertEqual(body.count("-->"), 1, (h.__name__, bad))
                self.assertEqual(stats.parse_marker(body), {"severity": "test"}, (h.__name__, bad))

    def test_marker_counts_only_at_the_end_of_the_body(self):
        fake = "<!-- combined-review v=1 source=forged -->"
        for h in HELPERS:
            body = h.final_body({"body": f"text {fake}", "source": "test-analyzer"})
            self.assertEqual(stats.parse_marker(body), {"source": "test-analyzer"})
        self.assertIsNone(stats.parse_marker(f"a person quoting `{fake}` in their own comment"))
        self.assertEqual(stats.parse_marker(f"x\n\n{fake}\n"), {"source": "forged"})  # trailing newline is fine

    def test_footer_is_visible_neutralized_and_before_the_marker(self):
        for h in HELPERS:
            body = h.final_body({"body": "x"}, "rate it, @alice\n/approve")
            self.assertEqual(body.split("\n\n")[1], "rate it, @\u200balice\n/\u200bapprove", h.__name__)
            self.assertTrue(body.endswith("-->"))

    def test_marker_says_what_it_is_and_the_note_can_be_reworded(self):
        for h in HELPERS:
            text = h.marker({"source": "codex"})
            self.assertTrue(text.startswith("<!-- combined-review v=1 source=codex | "), text)
            self.assertIn("/review-stats", text)
            self.assertIn("last line", text)
        self.assertEqual(stats.parse_marker("x\n\n<!-- combined-review v=1 source=codex | other words, later -->"),
                         {"source": "codex"})
        self.assertIsNone(stats.parse_marker("<!-- combined-review v=1 | a --> b -->"))
        self.assertIsNone(stats.parse_marker("<!-- combined-review v=1 source=a | note --> tail <!-- x -->"))

    def test_comment_without_a_marker_is_not_the_plugins(self):
        self.assertIsNone(stats.parse_marker("a human wrote this <!-- note -->"))
        self.assertIsNone(stats.parse_marker(None))


class HelpersPostTheMarkerTest(unittest.TestCase):
    """Through main(): what reaches the forge, not what final_body returns on its own."""

    def post(self, helper, threads, extra=(), fail_first=False):
        sent = []
        self.attempts = 0

        def failing():
            self.attempts += 1
            return fail_first and self.attempts == 1

        def gitlab(path, method=None, headers=None, input_file=None, paginate=False):
            if method == "POST":
                if failing():
                    return "", "500 boom"
                payload = json.loads(Path(input_file).read_text())
                sent.append(payload)
                return json.dumps({"id": "0123456789abcdef", "notes": [{"type": "DiffNote", "position": payload["position"]}]}), ""
            if "/discussions" in path:
                return "[]", ""
            return json.dumps({"diff_refs": {"base_sha": "b", "start_sha": "s", "head_sha": SHA}}), ""

        def github(path, method=None, headers=None, input_file=None, paginate=False):
            if method == "POST":
                if failing():
                    return "", "500 boom"
                payload = json.loads(Path(input_file).read_text())
                sent.append(payload)
                return json.dumps({"id": 1, "path": payload["path"], "line": payload["line"], "side": payload["side"]}), ""
            if "/comments" in path:
                return "[]", ""
            return json.dumps({"head": {"sha": SHA}}), ""

        fake, api, num = (gitlab, "glab_api", "--mr") if helper is GITLAB else (github, "gh_api", "--pr")
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "threads.json"
            file.write_text(json.dumps(threads), encoding="utf-8")
            argv = ["x", "--repo", "o/r", num, "1", "--threads", str(file), "--expected-head", SHA, *extra]
            err, out = io.StringIO(), io.StringIO()
            with patch.object(helper, api, side_effect=fake), patch("sys.argv", argv), \
                    redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit) as cm:
                helper.main()
        self.out = out.getvalue()
        return sent, cm.exception.code

    def test_posted_body_ends_with_the_marker_of_its_entry(self):
        for h in HELPERS:
            sent, code = self.post(h, [{"path": "a.py", "line": 3, "body": "Bug", "source": "codex", "severity": "critical"}])
            self.assertEqual(code, 0, h.__name__)
            self.assertEqual(stats.parse_marker(sent[0]["body"]), {"source": "codex", "severity": "critical", "rev": SHA, "full": "0"})
            self.assertEqual(sent[0]["body"].split("\n\n")[0], "Bug")

    def test_coverage_goes_into_the_marker_and_only_from_the_argument(self):
        entry = {"path": "a.py", "line": 3, "body": "Bug", "rev": "b" * 40, "full": "1", "coverage": "full"}
        installed = re.compile(r"<!-- combined-review v=1((?: [a-z]+=[a-z0-9_-]+)*)(?: \|(?:(?!--).)*)? -->\s*\Z")  # 1.26-1.30
        for h in HELPERS:
            for extra, full in (([], "0"), (["--coverage", "partial"], "0"), (["--coverage", "full"], "1")):
                body = self.post(h, [entry], extra)[0][0]["body"]
                self.assertEqual(stats.parse_marker(body), {"rev": SHA, "full": full}, (h.__name__, extra))
                self.assertTrue(installed.search(body), "a plugin not updated yet must still count this thread")

    def test_two_findings_on_one_line_in_one_run_post_one_thread(self):
        # the forge was read before the loop, so the first thread of this run is not in that list
        same = [{"path": "a.py", "line": 3, "body": "First"}, {"path": "a.py", "line": 3, "body": "Second"},
                {"path": "a.py", "line": 4, "body": "Other line"}]
        for h in HELPERS:
            sent, code = self.post(h, same)
            self.assertEqual([p["body"].split("\n\n")[0] for p in sent], ["First", "Other line"], h.__name__)
            self.assertEqual(code, 0, h.__name__)
            # the id the caller replies into: whole, as the forge gave it
            self.assertIn("thread 0123456789abcdef already" if h is GITLAB else "thread 1 already", self.out, h.__name__)

    def test_failed_post_does_not_cover_its_line_and_other_paths_and_sides_are_other_places(self):
        for h in HELPERS:
            sent, code = self.post(h, [{"path": "a.py", "line": 3, "body": "First"}, {"path": "a.py", "line": 3, "body": "Second"}],
                                   fail_first=True)
            self.assertEqual([p["body"].split("\n\n")[0] for p in sent], ["Second"], h.__name__)  # not a DUP of nothing
            self.assertEqual(code, 1, h.__name__)
            sent, code = self.post(h, [{"path": "a.py", "line": 3, "body": "New side"}, {"path": "b.py", "line": 3, "body": "Other file"},
                                       {"path": "a.py", "old_line": 3, "body": "Old side"}])
            self.assertEqual(len(sent), 3, h.__name__)

    def test_footer_argument_reaches_the_posted_body(self):
        for h in HELPERS:
            sent, _ = self.post(h, [{"path": "a.py", "line": 3, "body": "Bug"}], ["--footer", "rate this"])
            self.assertEqual(sent[0]["body"].split("\n\n")[1:], ["rate this", GITLAB.marker({}, SHA)])
            sent, _ = self.post(h, [{"path": "a.py", "line": 3, "body": "Bug"}])
            self.assertEqual(sent[0]["body"].split("\n\n")[1:], [GITLAB.marker({}, SHA)])

    def test_malformed_source_or_severity_stops_the_run_before_anything_is_posted(self):
        good = {"path": "a.py", "line": 3, "body": "Bug", "source": "codex"}
        for h in HELPERS:
            for key, bad in (("source", "code-reviewer, codex"), ("source", "[source: codex]"),
                             ("severity", "Critical"), ("severity", 7), ("source", ""), ("class", "Dead Flag")):
                sent, code = self.post(h, [good, {"path": "b.py", "line": 4, "body": "Bug", key: bad}])
                self.assertEqual(sent, [], (h.__name__, bad))
                self.assertIn("nothing posted", str(code), (h.__name__, bad))


class CollectTest(unittest.TestCase):
    """Collectors on forge-shaped answers: field names, reaction names, pages, the date window."""

    def gh_comment(self, body, created, author, reactions, more=False):
        return {"body": body, "createdAt": created, "author": author and {"login": author}, "url": f"https://gh/{body[0]}",
                "reactions": {"pageInfo": {"hasNextPage": more},
                              "nodes": [{"content": c, "user": u and {"login": u}} for c, u in reactions]}}

    def github(self, pages_of_7, more_reactions=False):
        asked = []

        def gh_json(*args):
            n = next(a for a in args if a.startswith("n="))[2:]
            after = next((a[6:] for a in args if a.startswith("after=")), None)
            asked.append((n, after))
            nodes = pages_of_7[0 if after is None else 1] if n == "7" else []
            last = n != "7" or after is not None or len(pages_of_7) == 1
            return {"data": {"repository": {"pullRequest": {"reviewThreads": {
                "pageInfo": {"hasNextPage": not last, "endCursor": "CUR"}, "nodes": nodes}}}}}

        merged = {"updated_at": "2026-03-05T00:00:00Z", "merged_at": "2026-03-04T00:00:00Z"}
        prs = [{"number": 7, **merged}, {"number": 7, **merged},
               {"number": 8, "updated_at": "2026-02-01T00:00:00Z"}]
        self.unread = []
        with patch.object(stats.sweep, "gh_pages", return_value=prs) as listing, \
                patch.object(stats.sweep, "gh_json", side_effect=gh_json):
            result = stats.aggregate(stats.collect("github", "o/r", SINCE, unread=self.unread))
        (path,), _ = listing.call_args
        self.assertTrue(path.startswith("repos/o/r/pulls?"), path)
        self.assertIn("state=all", path)      # merged PRs are most of the history
        self.assertNotIn("sort=", path)       # sorted by `updated`, a PR can slip between pages
        return result, asked

    def test_github_query_asks_for_what_the_collector_reads(self):
        for piece in ("isResolved", "isOutdated", "answers:comments(first:50){nodes{body author{login}}}", "comments(first:1)", "totalCount", "body", "createdAt", " url ", "author{login}",
                      "pageInfo{hasNextPage}", "content user{login}"):
            self.assertIn(piece, stats.GH_THREADS)

    def test_github_reads_reactions_resolution_and_every_page_of_fresh_prs_once(self):
        page1 = [{"isResolved": True, "comments": {"totalCount": 3, "nodes": [self.gh_comment(
            "a" + mark("codex", "critical"), "2026-03-02T10:00:00Z", "rev",
            [("THUMBS_UP", "author"), ("THUMBS_UP", "rev"), ("THUMBS_DOWN", None), ("HEART", "author")])]}},
            {"isResolved": True, "comments": {"nodes": [self.gh_comment("human", "2026-03-02T10:00:00Z", "rev", [])]}}]
        page2 = [{"isResolved": False, "comments": {"totalCount": 1, "nodes": [self.gh_comment(
            "b" + mark("codex", "finding"), "2026-03-03T10:00:00Z", None, [("THUMBS_DOWN", None)])]}},
            {"isResolved": False, "comments": {"totalCount": 1, "nodes": [self.gh_comment(
                "c" + mark("codex", "finding"), "2026-03-03T10:00:00Z", "rev", [("THUMBS_UP", "rev")])]}},
            {"isResolved": False, "comments": {"totalCount": 2, "nodes": [self.gh_comment(
                "d" + mark("codex", "finding"), "2026-03-03T10:00:00Z", "rev", [])]}}]
        s, asked = self.github([page1, page2])
        self.assertEqual(asked, [("7", None), ("7", "CUR")])  # PR 7 once though listed twice; stale PR 8 never
        # a: one up and one down from others is a tie; b: rejected; c: own thumb only, merged, untouched
        # -> ignored; d: a reply is an answer, not ignored
        self.assertEqual(s["total"], {"threads": 4, "resolved": 1, "useful": 0, "rejected": 1, "ignored": 1, "unrated": 2,
                                      "fixed": 0, "ticketed": 0, "outcome_unknown": 0})
        self.assertEqual(s["rejected_threads"],
                         [{"pr": 7, "source": "codex", "severity": "finding", "class": "unclassified", "url": "https://gh/b"}])
        self.assertEqual([r["url"] for r in s["open_after_merge"]], ["https://gh/b", "https://gh/c", "https://gh/d"])
        self.assertEqual((s["prs"], s["posters"]), (1, 2))

    def test_github_thread_with_more_reactions_than_one_page_is_an_error_not_a_smaller_number(self):
        node = {"isResolved": True, "comments": {"nodes": [self.gh_comment(
            "a" + mark("codex", "critical"), "2026-03-02T10:00:00Z", "rev", [], more=True)]}}
        s, _ = self.github([[node]])
        self.assertEqual(s["total"]["threads"], 0)  # the whole PR is left out, not counted in part
        self.assertEqual(self.unread, [{"pr": 7, "error": "a thread has more than 100 reactions"}])

    def test_github_crowded_thread_that_is_not_counted_does_not_stop_the_run(self):
        human = {"isResolved": True, "comments": {"nodes": [self.gh_comment("human", "2026-03-02T10:00:00Z", "rev", [], more=True)]}}
        old = {"isResolved": True, "comments": {"nodes": [self.gh_comment(
            "a" + mark("codex", "critical"), "2026-01-02T10:00:00Z", "rev", [], more=True)]}}
        s, _ = self.github([[human, old]])
        self.assertEqual(s["total"]["threads"], 0)
        self.assertEqual(self.unread, [])

    def test_github_unreadable_pr_does_not_cost_the_prs_after_it(self):
        fresh = {"updated_at": "2026-03-05T00:00:00Z", "merged_at": None}
        good = {"data": {"repository": {"pullRequest": {"reviewThreads": {"pageInfo": {"hasNextPage": False}, "nodes": [
            {"isResolved": False, "comments": {"totalCount": 1, "nodes": [self.gh_comment(
                "a" + mark("codex", "finding"), "2026-03-01T00:00:00Z", "rev", [])]}}]}}}}}

        def gh_json(*args):
            if "n=9" in args:
                raise SystemExit("gh api ... failed (1): 502")
            return good

        unread = []
        with patch.object(stats.sweep, "gh_pages", return_value=[{"number": 9, **fresh}, {"number": 7, **fresh}]), \
                patch.object(stats.sweep, "gh_json", side_effect=gh_json):
            threads = stats.collect("github", "o/r", SINCE, unread=unread)
        self.assertEqual([u["pr"] for u in unread], [9])
        self.assertEqual(len(threads), 1)  # PR 7, and its thread created exactly at --since is in the window

    def test_gitlab_reads_first_note_resolution_and_award_emoji_of_marked_threads_only(self):
        asked = []

        def glab_pages(path):
            asked.append(path)
            if "/merge_requests/6/" in path:
                raise SystemExit("glab api ... failed (1): 500")
            if path.endswith("/discussions"):
                return [
                    {"resolved": False, "notes": [{"id": 11, "body": "a" + mark("code-reviewer", "critical"),
                                                   "created_at": "2026-03-02T10:00:00.000Z", "resolved": True,
                                                   "author": {"username": "rev"}},
                                                  {"system": True}, {"body": "reply"}]},
                    {"notes": [{"id": 14, "body": "s" + mark("code-reviewer", "finding"), "created_at": "2026-03-02T10:00:00.000Z",
                                "author": {"username": "rev"}}, {"system": True, "author": {"username": "author"}}]},
                    {"notes": [{"id": 15, "body": "h" + mark("code-reviewer", "finding"), "created_at": "2026-03-02T10:00:00.000Z",
                                "author": {"username": "rev"}}, {"body": "why?", "author": {"username": "author"}}]},
                    {"notes": [{"id": 16, "body": "p" + mark("code-reviewer", "finding"), "created_at": "2026-03-02T10:00:00.000Z",
                                "author": {"username": "rev"}}, {"body": "ping", "author": {"username": "rev"}}]},
                    {"notes": [{"id": 12, "body": "human", "created_at": "2026-03-02T10:00:00.000Z",
                                "author": {"username": "rev"}}]},
                    {"notes": []},
                    {"notes": [{"id": 13, "body": "old" + mark("code-reviewer", "critical"),
                                "created_at": "2026-01-02T10:00:00.000Z", "resolved": True, "author": None}]},
                ]
            if "/award_emoji" in path and "/notes/11/" not in path:
                return []
            if "/award_emoji" in path:
                return [{"name": "thumbsup", "user": {"username": "author"}}, {"name": "thumbsup", "user": {"username": "rev"}},
                        {"name": "thumbsdown_tone3", "user": {"username": "other"}}, {"name": "heart", "user": None}]
            mr = {"iid": 5, "state": "merged", "web_url": "https://gl/g/p/-/merge_requests/5"}
            return [{"iid": 6}, mr, mr]  # the unreadable one first: what follows it must still be read

        unread = []
        with patch.object(stats.sweep, "glab_pages", side_effect=glab_pages):
            s = stats.aggregate(stats.collect("gitlab", "g/p", SINCE, unread=unread))
        self.assertEqual(unread, [{"pr": 6, "error": "glab api ... failed (1): 500"}])  # MR 5 is still counted
        # 11: resolved, a tie of thumbs. 14: only a system note -> ignored. 15: a person answered -> not ignored.
        # 16: only the poster's own ping -> ignored.
        self.assertEqual(s["total"], {"threads": 4, "resolved": 1, "useful": 0, "rejected": 0, "ignored": 2, "unrated": 3,
                                      "fixed": 0, "ticketed": 0, "outcome_unknown": 4})  # no thread sits on a line
        self.assertEqual([r["url"] for r in s["open_after_merge"]],
                         [f"https://gl/g/p/-/merge_requests/5#note_{n}" for n in (14, 15, 16)])
        self.assertEqual(sum("/5/discussions" in p for p in asked), 1)  # MR 5 once though listed twice
        self.assertEqual(sorted(p.split("/notes/")[1] for p in asked if "/award_emoji" in p),
                         ["11/award_emoji", "14/award_emoji", "15/award_emoji", "16/award_emoji"])  # not the old thread 13
        self.assertIn("state=all", asked[0])
        self.assertIn("updated_after=2026-03-01", asked[0])
        with patch.object(stats.sweep, "glab_pages", side_effect=lambda p: [{"iid": 5, "state": "opened"}] if "?" in p else glab_pages(p)):
            self.assertEqual(stats.aggregate(stats.collect("gitlab", "g/p", SINCE))["total"]["ignored"], 0)  # not merged: still waiting


class OutcomeTest(unittest.TestCase):
    """What became of a finding: the rule itself, then the fields each forge feeds it."""

    def never(self):
        self.fail("the commit list costs a request: asked for only when a reply holds something hex")

    def test_changed_line_or_a_named_commit_of_this_pr_is_a_fix(self):
        before, after = stats.sweep.ts("2026-03-01T00:00:00Z"), stats.sweep.ts("2026-03-03T00:00:00Z")
        created = stats.sweep.ts("2026-03-02T00:00:00Z")
        commits = lambda: [("81f8efb2aa00", after), ("0bcd59bb1122", after), ("01d01d01d01d", before)]
        self.assertEqual(stats.outcome(True, "finding", [], "", self.never), "fixed")
        self.assertEqual(stats.outcome(False, "finding", ["Fixed in `81f8efb2`: the code is kept"], "", commits), "fixed")
        self.assertEqual(stats.outcome(None, "finding", ["see 0bcd59bb1122"], "", commits), "fixed")
        # hex that is no commit of this PR: an amount, a colour, another branch's commit
        self.assertEqual(stats.outcome(False, "finding", ["the sum is 1234567, colour ff112233, see abcdef0"], "", commits),
                         "none")
        self.assertEqual(stats.outcome(False, "finding", ["by design", None], "", self.never), "none")
        # a commit older than the thread fixed nothing in it; one the finding named is the subject, not the fix
        self.assertEqual(stats.outcome(False, "finding", ["done on purpose in 01d01d01"], "", commits, created), "none")
        self.assertEqual(stats.outcome(False, "finding", ["Fixed in 81f8efb2"], "", commits, created), "fixed")
        self.assertEqual(stats.outcome(False, "broken since 81f8efb2aa", ["81f8efb2 is fine"], "", commits, created), "none")

    def test_new_issue_key_in_a_reply_is_a_ticket_and_known_keys_are_not(self):
        own = "feat: [PROJ-10] first step feature/PROJ-10-part-1 Depends on PROJ-9"
        self.assertEqual(stats.outcome(False, "finding", ["Out of scope, filed PROJ-123"], own, self.never), "ticket")
        self.assertEqual(stats.outcome(None, "finding", ["filed PROJ-123"], own, self.never), "ticket")
        for known in ("part of PROJ-10 anyway", "PROJ-9 covers it"):  # title, branch, description
            self.assertEqual(stats.outcome(False, "finding", [known], own, self.never), "none")
        # the finding itself named the key: repeating it in the answer moves nothing anywhere
        self.assertEqual(stats.outcome(False, "clashes with PROJ-77", ["PROJ-77 is not merged yet"], own, self.never), "none")
        self.assertEqual(stats.outcome(False, "finding", ["the file is UTF-8, hash is SHA-256, see CVE-2024-1234"], own,
                                       self.never), "none")
        self.assertEqual(stats.outcome(False, "finding", ["not on API-34, see MR-45"], own, self.never), "none")
        # a key glued to a suffix is still that key, in the branch and in the reply
        self.assertEqual(stats.outcome(False, "finding", ["part of PROJ-10"], "feature/PROJ-10_login", self.never), "none")
        self.assertEqual(stats.outcome(False, "finding", ["moved to PROJ-123_1"], own, self.never), "ticket")
        self.assertEqual(stats.keys("PROJ-10 XPROJ-10 PROJ-101"), {"PROJ-10", "XPROJ-10", "PROJ-101"})

    def test_thread_on_no_line_with_no_other_evidence_is_unknown_not_none(self):
        self.assertEqual(stats.outcome(None, "finding", ["ok"], "", self.never), "unknown")
        self.assertEqual(stats.outcome(None, "finding", [], "", self.never), "unknown")

    def test_gitlab_feeds_the_line_the_replies_the_mr_keys_and_asks_for_commits_once_when_needed(self):
        asked = []

        def note(i, head=None, *replies):
            first = {"id": i, "body": f"n{i}" + mark("code-reviewer", "finding"), "created_at": "2026-03-02T10:00:00.000Z",
                     "author": {"username": "rev"}, **({"position": {"head_sha": head}} if head else {})}
            return {"notes": [first, {"system": True, "body": "changed this line in version 2, PROJ-999"},
                              {"body": "also see c0ffee12 and PROJ-888", "author": {"username": "rev"}},  # the poster's own
                              *({"body": r, "author": {"username": "author"}} for r in replies)]}

        def glab_pages(path):
            asked.append(path)
            if path.endswith("/discussions"):
                return [note(1, "old"),                                  # the line is gone from head
                        note(2, "head", "Fixed in `c0ffee12`"),          # same line, a commit of this MR
                        note(3, "head", "Fixed in `c0ffee12` too"),
                        note(4, "head", "Later, filed PROJ-123"),
                        note(5, "head", "This is PROJ-10 itself, like PROJ-11 and PROJ-12"),  # title, branch, description
                        note(6, "head", "n6 is by design"),
                        note(8, "head", "Fixed in `01d01d01`"),          # a commit from before the thread
                        note(7, None, "ok")]                             # not on a line
            if path.endswith("/commits"):
                return [{"id": "c0ffee12deadbeef", "created_at": "2026-03-03T10:00:00.000Z"},
                        {"id": "01d01d01deadbeef", "created_at": "2026-03-01T10:00:00.000Z"}]
            if "/award_emoji" in path:
                return []
            return [{"iid": 5, "state": "merged", "merged_at": "2026-03-04T00:00:00Z", "sha": "head",
                     "title": "feat: [PROJ-10] x", "source_branch": "feature/PROJ-11_x", "description": "after PROJ-12",
                     "web_url": "https://gl/g/p/-/merge_requests/5"}]

        with patch.object(stats.sweep, "glab_pages", side_effect=glab_pages):
            s = stats.aggregate(stats.collect("gitlab", "g/p", SINCE, unread=[]))
        self.assertEqual([t["outcome"] for t in s["threads"]],
                         ["fixed", "fixed", "fixed", "ticket", "none", "none", "none", "unknown"])
        self.assertEqual((s["total"]["fixed"], s["total"]["ticketed"], s["total"]["outcome_unknown"]), (3, 1, 1))
        with patch.object(stats.sweep, "glab_pages", side_effect=glab_pages), \
                patch.object(stats, "keys", side_effect=lambda text: found.append(text) or set()):
            found = []
            stats.collect("gitlab", "g/p", SINCE, unread=[])
        self.assertTrue(any(str(t).startswith("n4") for t in found))  # the finding's own text reaches the rule
        line = stats.render({**s, "forge": "gitlab", "host": "h", "repo": "g/p"}, "2026-03-01").splitlines()[2]
        self.assertTrue(line.rstrip().endswith("fixed   3   ticket   1"), line)
        # two collections above, one request each: asked once per MR however many replies name a hash
        self.assertEqual(sum(p.endswith("/merge_requests/5/commits") for p in asked), 2)

    def test_github_feeds_is_outdated_and_the_replies_after_the_finding(self):
        def node(i, outdated, *replies):
            body = f"n{i}" + mark("codex", "finding")
            first = {"body": body, "createdAt": "2026-03-02T10:00:00Z", "author": {"login": "rev"}, "url": f"https://gh/{i}",
                     "reactions": {"pageInfo": {"hasNextPage": False}, "nodes": []}}
            return {"isResolved": True, "isOutdated": outdated, "comments": {"totalCount": 1 + len(replies), "nodes": [first]},
                    "answers": {"nodes": [{"body": body + " PROJ-555"}, {"body": "c0ffee12 PROJ-888", "author": {"login": "rev"}},
                                          *({"body": r, "author": {"login": "author"}} for r in replies)]}}

        nodes = [node(1, True), node(2, False, "Fixed in c0ffee12"), node(3, False, "Filed PROJ-123"), node(4, False, "no")]
        page = {"data": {"repository": {"pullRequest": {"reviewThreads": {
            "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}}}}}
        asked = []

        def gh_pages(path):
            asked.append(path)
            if path.endswith("/commits?per_page=100"):
                return [{"sha": "c0ffee12deadbeef", "commit": {"committer": {"date": "2026-03-03T10:00:00Z"}}}]
            return [{"number": 7, "updated_at": "2026-03-05T00:00:00Z", "merged_at": "2026-03-04T00:00:00Z",
                     "title": "PROJ-10 x", "head": {"ref": "feature/PROJ-10"}, "body": None}]

        with patch.object(stats.sweep, "gh_pages", side_effect=gh_pages), \
                patch.object(stats.sweep, "gh_json", return_value=page):
            s = stats.aggregate(stats.collect("github", "o/r", SINCE, unread=[]))
        # the first of `answers` is the finding itself: its text is not a reply
        self.assertEqual([t["outcome"] for t in s["threads"]], ["fixed", "fixed", "ticket", "none"])
        self.assertEqual(asked.count("repos/o/r/pulls/7/commits?per_page=100"), 1)


class AggregateTest(unittest.TestCase):
    def threads(self):
        raw = [
            (1, "a" + mark("code-reviewer", "critical"), "2026-03-02T10:00:00Z", "rev", True,
             [("up", "author"), ("up", "rev"), ("down", "other"), (None, "other")]),
            (1, "b" + mark("code-reviewer", "finding"), "2026-03-02T10:00:00Z", "rev", False, [], True, 0, "u/b"),
            (1, "d" + mark("code-reviewer", "finding"), "2026-03-02T10:00:00Z", "rev", False, [], False, 0, "u/d"),
            (1, "e" + mark("code-reviewer", "finding"), "2026-03-02T10:00:00Z", "rev", False,
             [("up", "author"), ("up", "other")], True, 0, "u/e"),
            (2, "c" + mark("test-analyzer", "test"), "2026-03-03T10:00:00.000Z", "rev2", True, [("down", "author")],
             True, 1, "u/c"),
            (2, "plain human thread", "2026-03-03T10:00:00Z", "rev2", True, [("up", "author")]),
            (3, "old" + mark("code-reviewer", "critical"), "2026-01-01T10:00:00Z", "rev", True, []),
        ]
        with patch.object(stats, "gitlab_threads", return_value=raw):
            return stats.collect("gitlab", "g/p", SINCE)

    def test_counts_marked_threads_in_the_window_and_drops_own_reactions(self):
        s = stats.aggregate(self.threads())
        self.assertEqual((s["prs"], s["posters"]), (2, 2))
        # by thread: a is a tie (one up, one down from others), e is useful once though it has two thumbs,
        # b is ignored (merged, nothing happened), d is open on an unmerged MR - not ignored yet
        self.assertEqual(s["total"], {"threads": 5, "resolved": 2, "useful": 1, "rejected": 1, "ignored": 1, "unrated": 2,
                                      "fixed": 0, "ticketed": 0, "outcome_unknown": 5})
        self.assertEqual(s["by_source"]["code-reviewer"],
                         {"threads": 4, "resolved": 1, "useful": 1, "rejected": 0, "ignored": 1, "unrated": 2,
                          "fixed": 0, "ticketed": 0, "outcome_unknown": 4})
        self.assertEqual(s["by_severity"]["test"]["threads"], 1)
        self.assertEqual(s["rejected_threads"],
                         [{"pr": 2, "source": "test-analyzer", "severity": "test", "class": "unclassified", "url": "u/c"}])
        self.assertEqual([r["url"] for r in s["open_after_merge"]], ["u/b", "u/e"])  # d is on an unmerged MR

    def test_what_counts_as_ignored_and_as_one_vote(self):
        def one(resolved, reactions, merged=True, replies=0):
            return stats.aggregate([stats.thread(1, "x" + mark("codex", "finding"), "2026-03-02T10:00:00Z", "rev",
                                                 resolved, reactions, merged, replies, "u")])["total"]
        self.assertEqual(one(True, [])["ignored"], 0)                       # closed without a word is not ignored
        self.assertEqual(one(False, [])["ignored"], 1)
        self.assertEqual(one(False, [(None, "author")])["ignored"], 0)      # a heart is a reaction
        self.assertEqual(one(False, [(None, "rev")])["ignored"], 1)         # the poster's own is not
        tie = one(False, [("up", "ann"), ("up", "ann"), ("down", "bob")])   # thumbsup + thumbsup_tone2 of one person
        self.assertEqual((tie["useful"], tie["rejected"]), (0, 0))
        self.assertEqual(one(False, [("up", None), ("up", None), ("down", "bob")])["useful"], 1)  # two deleted accounts are two

    def render(self, threads):
        where = {"forge": "gitlab", "host": "git.example", "repo": "g/p"}
        return stats.render({**where, **stats.aggregate(threads)}, "2026-03-01")

    def test_render_of_nothing_names_the_repository_and_does_not_claim_one_cause(self):
        text = self.render([])
        self.assertTrue(text.startswith("gitlab git.example g/p\n"))
        self.assertIn("No marked threads found", text)
        self.assertIn("another repository", text)

    def test_render_has_a_line_per_source(self):
        text = self.render(self.threads())
        self.assertIn("since 2026-03-01 UTC: 5 on 2 PR/MR, posted by 2 reviewer(s)", text)
        self.assertRegex(text, r"total\s+5 threads\s+resolved\s+2 \(40%\)\s+useful\s+1\s+rejected\s+1\s+ignored\s+1\s+unrated\s+2")
        self.assertRegex(text, r"test-analyzer\s+1 threads\s+resolved\s+1\s+useful")  # one thread: no "100%"
        self.assertNotIn("100%", text)
        self.assertRegex(text, r"code-reviewer\s+4 threads\s+resolved\s+1\s+useful")  # four threads: still no share
        self.assertIn("\n  test-analyzer unclassified u/c\n", text)
        self.assertTrue(text.endswith("Left open on merged PR/MR: 2 thread(s) - list them with --debt"), text[-200:])
        where = {"forge": "gitlab", "host": "git.example", "repo": "g/p", "debt": True}
        listed = stats.render({**where, **stats.aggregate(self.threads())}, "2026-03-01")
        self.assertTrue(listed.endswith("Left open on merged PR/MR:\n  code-reviewer unclassified u/b\n  code-reviewer unclassified u/e"), listed[-200:])

    def test_unread_prs_are_named_and_do_not_read_as_no_threads(self):
        text = self.render([])
        where = {"forge": "gitlab", "host": "git.example", "repo": "g/p", "unread": [{"pr": 6, "error": "500"}]}
        text = stats.render({**where, **stats.aggregate([])}, "2026-03-01")
        self.assertNotIn("No marked threads found", text)
        self.assertEqual(stats.incomplete(where["unread"]),
                         "INCOMPLETE: 1 PR/MR could not be read and are not counted: 6\n  first error: 500")
        self.assertEqual(stats.incomplete([]), "")


class GroupTest(unittest.TestCase):
    """`--group`: one listing for the whole group, a repository appears when a marked thread was found in it."""

    def collect(self):
        asked = []

        def glab_pages(path):
            asked.append(path)
            if path.startswith("groups/"):
                a = {"id": 100, "iid": 5, "project_id": 31, "state": "merged", "web_url": "https://gl/g/a/-/merge_requests/5",
                     "references": {"full": "g/a!5"}}
                b = {"id": 200, "iid": 5, "project_id": 32, "state": "opened", "web_url": "https://gl/g/sub/b/-/merge_requests/5",
                     "references": {"full": "g/sub/b!5"}}
                broken = {"id": 300, "iid": 9, "project_id": 33, "references": {"full": "g/c!9"}}
                return [broken, a, b, a]
            if path.startswith("projects/33/"):
                raise SystemExit("403")
            if path.endswith("/discussions"):
                body = ("x" if "projects/31/" in path else "y") + mark("code-reviewer", "finding")
                return [{"notes": [{"id": 1, "body": body, "created_at": "2026-03-02T10:00:00Z", "author": {"username": "rev"}}]}]
            return []

        self.unread = []
        with patch.object(stats.sweep, "glab_pages", side_effect=glab_pages):
            return stats.collect("gitlab", "g/top", SINCE, unread=self.unread, group=True), asked

    def test_group_listing_feeds_per_project_reads_and_names_each_repository(self):
        threads, asked = self.collect()
        self.assertTrue(asked[0].startswith("groups/g%2Ftop/merge_requests?"), asked[0])
        # non_archived: the forge's default leaves archived projects out
        for part in ("state=all", "scope=all", "non_archived=false", "updated_after=2026-03-01"):
            self.assertIn(part, asked[0])
        # same iid in two projects is two MRs; the one listed twice is read once; by project id, not by path
        self.assertEqual(sorted(p for p in asked if p.endswith("/discussions")),
                         ["projects/31/merge_requests/5/discussions", "projects/32/merge_requests/5/discussions",
                          "projects/33/merge_requests/9/discussions"])
        self.assertEqual(sorted((t["pr"], t["repo"]) for t in threads), [("g/a!5", "g/a"), ("g/sub/b!5", "g/sub/b")])
        self.assertEqual(self.unread, [{"pr": "g/c!9", "error": "403"}])  # named with its repository; the rest still read
        s = stats.aggregate(threads, repos=True)
        self.assertEqual(s["prs"], 2)
        self.assertEqual(sorted(t["url"] for t in threads),
                         ["https://gl/g/a/-/merge_requests/5#note_1", "https://gl/g/sub/b/-/merge_requests/5#note_1"])
        self.assertEqual({k: r["threads"] for k, r in s["by_repo"].items()}, {"g/a": 1, "g/sub/b": 1})
        text = stats.render({"forge": "gitlab", "host": "h", "repo": "g/top", **s}, "2026-03-01")
        self.assertIn("By repository:\n  g/a      ", text)  # padded to the longest path, `g/sub/b`

    def test_one_repository_report_has_no_repository_breakdown(self):
        one = stats.thread(1, "x" + mark("codex", "finding"), "2026-03-02T10:00:00Z", "rev", False, [])
        self.assertNotIn("by_repo", stats.aggregate([one]))
        # a group with nothing in it still has the key: a scheduled reader must not fail in an empty week
        empty = stats.aggregate([], repos=True)
        self.assertEqual(empty["by_repo"], {})
        text = stats.render({"forge": "gitlab", "host": "h", "repo": "g/top", **empty}, "2026-03-01")
        self.assertIn("cannot read the repositories of this group", text)
        self.assertNotIn("fork", text)

    def test_group_argument_names_the_group_and_is_gitlab_only_and_excludes_repo(self):
        def run(forge, *argv):
            out, err = io.StringIO(), io.StringIO()
            with patch.object(stats.sweep, "detect", return_value=(forge, "git.example", "g/p")), \
                    patch.object(stats, "collect", return_value=[]) as collect, patch("sys.argv", ["x", *argv]), \
                    redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit) as cm:
                stats.main()
            return out.getvalue(), cm.exception.code, collect

        text, code, collect = run("gitlab", "--since", "2026-03-01", "--group", "g/top")
        self.assertTrue(text.startswith("gitlab git.example g/top\n"))
        self.assertEqual((collect.call_args.args[:2], collect.call_args.kwargs["group"]), (("gitlab", "g/top"), True))
        _, code, collect = run("github", "--since", "2026-03-01", "--group", "org")
        self.assertIn("--group reads a GitLab group", str(code))
        collect.assert_not_called()
        _, code, collect = run("gitlab", "--since", "2026-03-01", "--group", "g", "--repo", "g/p")
        self.assertEqual(code, 2)  # argparse: not both
        _, code, collect = run("gitlab", "--since", "2026-03-01", "--group", "")
        self.assertIn("empty value", str(code))  # not a silent report on the repository of origin
        collect.assert_not_called()


class MainTest(unittest.TestCase):
    def run_main(self, *argv, unread=()):
        out = io.StringIO()

        def fake(forge, repo, since, unread):
            unread.extend(self.unread)
            return []

        self.unread = list(unread)
        with patch.object(stats.sweep, "detect", return_value=("gitlab", "git.example", "g/p")) as detect, \
                patch.object(stats, "collect", side_effect=fake) as collect, \
                patch("sys.argv", ["x", *argv]), redirect_stdout(out), self.assertRaises(SystemExit) as cm:
            stats.main()
        self.code = cm.exception.code
        return out.getvalue(), detect, collect

    def test_repo_argument_replaces_the_repository_of_origin(self):
        text, _, collect = self.run_main("--since", "2026-03-01", "--repo", "up/stream")
        self.assertEqual(collect.call_args.args[:2], ("gitlab", "up/stream"))
        self.assertTrue(text.startswith("gitlab git.example up/stream\n"))
        self.assertEqual(self.code, 0)

    def test_unread_pr_makes_the_report_incomplete_and_the_exit_code_nonzero(self):
        text, _, _ = self.run_main("--since", "2026-03-01", unread=[{"pr": 6, "error": "500"}])
        self.assertIn("INCOMPLETE: 1 PR/MR", text)
        self.assertEqual(self.code, 1)
        text, _, _ = self.run_main("--since", "2026-03-01", "--json", unread=[{"pr": 6, "error": "500"}])
        self.assertEqual(json.loads(text)["unread"], [{"pr": 6, "error": "500"}])

    def test_debt_flag_lists_the_threads_left_open_on_merged_prs(self):
        left = stats.thread(1, "x" + mark("codex", "finding"), "2026-03-02T10:00:00Z", "rev", False, [], True, 1, "u/left")
        for flag, expected in ((["--debt"], "Left open on merged PR/MR:\n  codex unclassified u/left\n"),
                               ([], "Left open on merged PR/MR: 1 thread(s) - list them with --debt\n")):
            out = io.StringIO()
            with patch.object(stats.sweep, "detect", return_value=("gitlab", "git.example", "g/p")), \
                    patch.object(stats, "collect", return_value=[left]), \
                    patch("sys.argv", ["x", "--since", "2026-03-01", *flag]), redirect_stdout(out), self.assertRaises(SystemExit):
                stats.main()
            self.assertTrue(out.getvalue().endswith(expected), out.getvalue()[-120:])

    def test_merged_flag_counts_only_threads_on_merged_prs(self):
        args = ("x" + mark("codex", "finding"), "2026-03-02T10:00:00Z", "rev", True, [])
        both = [stats.thread(1, *args, True), stats.thread(2, *args, False)]
        for flag, threads, word in ((["--merged"], 1, "merged since 2026-03-01 UTC: 1 on 1 PR/MR"), ([], 2, "threads since 2026-03-01 UTC: 2 on 2 PR/MR")):
            out = io.StringIO()
            with patch.object(stats.sweep, "detect", return_value=("gitlab", "git.example", "g/p")), \
                    patch.object(stats, "collect", return_value=list(both)), \
                    patch("sys.argv", ["x", "--since", "2026-03-01", *flag]), redirect_stdout(out), self.assertRaises(SystemExit):
                stats.main()
            self.assertIn(word, out.getvalue())
            with patch.object(stats.sweep, "detect", return_value=("gitlab", "git.example", "g/p")), \
                    patch.object(stats, "collect", return_value=list(both)), \
                    patch("sys.argv", ["x", "--since", "2026-03-01", "--json", *flag]), redirect_stdout(io.StringIO()) as js, \
                    self.assertRaises(SystemExit):
                stats.main()
            data = json.loads(js.getvalue())
            self.assertEqual((data["total"]["threads"], data["merged_only"]), (threads, bool(flag)))
        with patch.object(stats.sweep, "detect", return_value=("gitlab", "git.example", "g/p")), \
                patch.object(stats, "collect", return_value=[]) as collect, \
                patch("sys.argv", ["x", "--since", "2026-03-01", "--merged"]), redirect_stdout(io.StringIO()), \
                self.assertRaises(SystemExit):
            stats.main()
        self.assertIs(collect.call_args.kwargs.get("merged"), True)  # the flag reaches the listers, not only the filter
        out = io.StringIO()
        with patch.object(stats.sweep, "detect", return_value=("gitlab", "git.example", "g/p")), \
                patch.object(stats, "collect", return_value=[both[1]]), \
                patch("sys.argv", ["x", "--since", "2026-03-01", "--merged"]), redirect_stdout(out), self.assertRaises(SystemExit):
            stats.main()
        self.assertIn("Run without --merged", out.getvalue())  # not "nothing was posted"

    def test_merged_mode_reads_only_prs_merged_since_the_date_and_keeps_their_older_threads(self):
        old = "2026-01-10T10:00:00Z"  # written long before --since: counted, its MR merged after it
        mrs = [{"iid": 1, "merged_at": "2026-03-05T10:00:00Z", "state": "merged", "web_url": "u/1"},
               {"iid": 2, "merged_at": None, "state": "opened", "web_url": "u/2"},
               {"iid": 3, "merged_at": "2026-02-20T10:00:00Z", "state": "merged", "web_url": "u/3"}]
        asked = []

        def glab_pages(path):
            asked.append(path)
            if "/discussions" in path:
                return [{"notes": [{"id": 7, "body": "x" + mark("codex", "finding"), "created_at": old,
                                    "author": {"username": "rev"}, "resolved": True}]}]
            return [] if "award_emoji" in path else mrs
        with patch.object(stats.sweep, "glab_pages", side_effect=glab_pages):
            threads = stats.collect("gitlab", "g/p", SINCE, merged=True)
            self.assertEqual([p for p in asked if p.endswith("/discussions")], ["projects/g%2Fp/merge_requests/1/discussions"])
            self.assertEqual([(t["pr"], t["merged_at"], t["merged"]) for t in threads], [(1, "2026-03-05T10:00:00Z", True)])
            self.assertEqual(stats.collect("gitlab", "g/p", SINCE), [])  # without the flag the old thread is out
        # the same filter on the other two listers: only the PR/MR merged since the date is read, with no date floor
        listed = [{"iid": 1, "id": 11, "number": 1, "project_id": 31, "references": {"full": "g/a!1"},
                   "updated_at": "2026-03-06T10:00:00Z", "merged_at": "2026-03-05T10:00:00Z"},
                  {"iid": 2, "id": 12, "number": 2, "project_id": 31, "references": {"full": "g/a!2"},
                   "updated_at": "2026-03-06T10:00:00Z", "merged_at": None}]
        for lister, per_pr, pages in ((stats.gitlab_group_threads, "gitlab_mr_threads", "glab_pages"),
                                      (stats.github_threads, "github_pr_threads", "gh_pages")):
            for flag, expected in ((True, [(1, stats.EVER)]), (False, [(1, SINCE), (2, SINCE)])):
                with patch.object(stats.sweep, pages, return_value=listed), \
                        patch.object(stats, per_pr, return_value=[]) as read:
                    lister("g/a", SINCE, [], **({"merged": True} if flag else {}))
                pr_at, since_at = (1, 2) if per_pr == "gitlab_mr_threads" else (2, 3)
                self.assertEqual([(c.args[pr_at]["iid"], c.args[since_at]) for c in read.call_args_list], expected,
                                 (lister.__name__, flag))
        record = stats.aggregate(threads)["threads"][0]
        self.assertEqual((record["url"], record["source"], record["resolved"]), ("u/1#note_7", "codex", True))
        self.assertNotIn("poster", record)

    def test_json_flag_prints_json_naming_the_repository_and_plain_run_prints_text(self):
        text, detect, collect = self.run_main("--since", "2026-03-01", "--forge", "gitlab", "--json")
        self.assertEqual(json.loads(text)["repo"], "g/p")
        detect.assert_called_once_with("gitlab")
        self.assertEqual(collect.call_args.args, ("gitlab", "g/p", SINCE))  # midnight UTC, timezone-aware
        text, _, _ = self.run_main("--since", "2026-03-01")
        self.assertTrue(text.startswith("gitlab git.example g/p\n"))

    def test_bad_date_is_refused(self):
        self.run_main("--since", "March")
        self.assertIn("YYYY-MM-DD", str(self.code))


if __name__ == "__main__":
    unittest.main()
