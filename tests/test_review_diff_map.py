"""diff-map.py on real repositories: what counts as new, as removed and as not readable."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "plugins/combined-review/scripts/diff-map.py"
ENV = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull, "GIT_AUTHOR_NAME": "t",
       "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


class RepoTest(unittest.TestCase):
    """`main` is the target; `feature` is the PR/MR, with its first revision tagged `base`: what was reviewed."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo, self.out = Path(tmp.name) / "r", Path(tmp.name) / "out"
        self.repo.mkdir(), self.out.mkdir()
        self.git("init", "-q", "-b", "main")
        self.save({"a.kt": "one\ntwo\nthree\n", "wrapper.jar": b"\0\1", "run.sh": "echo\n", "lost.kt": "x\ny\n"})
        self.git("checkout", "-q", "-b", "feature")
        self.save({"a.kt": "one\ntwo\nthree\nmine\n"})
        self.git("tag", "base")

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], env=ENV, check=True, capture_output=True, text=True).stdout

    def save(self, files):
        """Write the files (None removes one) and record them as one revision."""
        for name, body in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if body is None:
                path.unlink()
            else:
                path.write_bytes(body if isinstance(body, bytes) else body.encode())
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "c")

    def make_executable(self, name):
        (self.repo / name).chmod(0o755)
        self.git("update-index", "--chmod=+x", name)
        self.git("commit", "-q", "-m", "mode")

    def on_main(self, files):
        self.git("checkout", "-q", "main")
        self.save(files)
        self.git("checkout", "-q", "feature")

    def run_script(self, *args, cwd=None):
        r = subprocess.run([sys.executable, str(SCRIPT), *args, "--out", str(self.out)], cwd=cwd or self.repo, env=ENV,
                           capture_output=True, text=True, encoding="utf-8")
        self.assertNotIn("Traceback", r.stderr)
        return r.returncode, (r.stdout.strip().splitlines() or [r.stderr])[-1], r.stdout

    def since(self):
        code, last, self.printed = self.run_script("since", "--baseline", "base", "--head", "feature", "--target", "main",
                                                   "--spec", "main...feature")
        self.assertEqual(code, 0, last)
        return last

    def positions(self, *args):
        code, last, self.printed = self.run_script("positions", *(args or ("--spec", "main...feature")))
        self.assertEqual(code, 0, last)
        return self.read("positions.txt")

    def read(self, name):
        return (self.out / name).read_text(encoding="utf-8").splitlines()


class PositionsTest(RepoTest):
    def test_added_lines_only_with_new_side_numbers(self):
        self.save({"a.kt": "zero\none\nthree\nmine\n+++ b/fake.kt\n"})
        self.assertEqual(self.positions(), ["a.kt:1", "a.kt:4", "a.kt:5"])

    def test_names_that_git_quotes_or_ends_with_a_tab(self):
        names = ["my file.kt", "Экран входа.kt", "app/[id]/page.tsx", 'say "hi".kt', "back\\slash.kt"]
        self.save({n: "x\n" for n in names})
        self.assertEqual(sorted(self.positions()), sorted(["a.kt:4", *(f"{n}:1" for n in names)]))

    def test_user_diff_settings_change_nothing(self):
        self.save({"src/b.kt": "1\n2\n3\n4\n5\n"})
        self.git("tag", "-f", "base")
        self.save({"src/b.kt": "x\n2\n3\n4\ny\n"})
        plain = self.positions("--spec", "base..feature")
        self.assertEqual(plain, ["src/b.kt:1", "src/b.kt:5"])
        for key, value in (("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true"), ("diff.interHunkContext", "9"),
                           ("color.diff", "always"), ("diff.external", "false"), ("core.quotepath", "true")):
            self.git("config", key, value)
            self.assertEqual(self.positions("--spec", "base..feature"), plain, key)

    def test_working_tree_with_untracked_files_from_a_subdirectory(self):
        self.repo.joinpath("a.kt").write_text("one\ntwo\nthree\nmine\nmore\n")
        self.repo.joinpath("sub").mkdir()
        self.repo.joinpath("sub/новый файл.kt").write_text("x\ny\n", encoding="utf-8")
        self.repo.joinpath("logo.png").write_bytes(b"\0\2")
        self.repo.joinpath("link").symlink_to("a.kt")
        code, last, _ = self.run_script("positions", "--spec", "HEAD", "--untracked", cwd=self.repo / "sub")
        self.assertEqual(code, 0, last)
        self.assertEqual(self.read("positions.txt"), ["a.kt:5", "link:1", "sub/новый файл.kt:1", "sub/новый файл.kt:2"])
        self.assertEqual(self.read("unread.txt"), ["link\tsymlink", "logo.png\tbinary"])
        self.assertEqual(self.read("touched.txt"), ["a.kt", "link", "logo.png", "sub/новый файл.kt"])

    def test_since_keeps_the_authors_lines_and_drops_what_a_merge_brought(self):
        self.on_main({"theirs.kt": "t\n"})
        self.git("merge", "-q", "--no-edit", "main")
        self.save({"Экран.kt": "new\n"})
        self.assertEqual(self.positions("--spec", "base..feature", "--own", "main...feature"), ["Экран.kt:1"])

    def test_unread_names_what_no_line_shows(self):
        self.make_executable("run.sh")
        self.save({"wrapper.jar": b"\0\2\3", "old.png": b"\0\7"})
        self.assertEqual(self.positions(), ["a.kt:4"])
        self.assertEqual(self.read("unread.txt"), ["old.png\tbinary", "run.sh\tmode 100644 -> 100755", "wrapper.jar\tbinary"])
        self.assertIn("wrapper.jar", self.printed)
        self.save({"wrapper.jar": None})  # a file that is gone holds nothing to read
        self.positions()
        self.assertEqual([u.split("\t")[0] for u in self.read("unread.txt")], ["old.png", "run.sh"])

    def test_touched_names_files_that_only_lost_lines_and_both_names_of_a_renamed_one(self):
        self.save({"lost.kt": None, "run.sh": None, "мой start.sh": "echo\n"})
        self.positions()
        self.assertEqual(self.read("touched.txt"), ["a.kt", "lost.kt", "run.sh", "мой start.sh"])

    def test_failed_git_is_not_an_empty_map(self):
        self.out.joinpath("positions.txt").write_text("stale:1\n")
        code, last, _ = self.run_script("positions", "--spec", "nowhere...feature")
        self.assertEqual(code, 2)
        self.assertTrue(last.startswith("POSITION MAP FAILED"), last)
        self.assertFalse((self.out / "positions.txt").exists(), "a stale map must not be used")


class SinceTest(RepoTest):
    def test_nothing_pushed(self):
        self.assertEqual(self.since(), "verdict: nothing-new")

    def test_added_and_removed_lines(self):
        self.save({"a.kt": "one\nthree\nmine\nmore\n"})
        self.assertEqual(self.since(), "verdict: new")
        self.assertEqual((self.read("positions.new"), self.read("removed.new")), (["a.kt:4"], ["a.kt\ttwo"]))
        self.assertEqual(self.read("positions.txt"), ["a.kt:4"])

    def test_only_a_binary_file_is_not_nothing(self):
        self.save({"wrapper.jar": b"\0\2\3"})
        self.assertEqual(self.since(), "verdict: unread-only")
        self.assertEqual(self.read("unread.txt"), ["wrapper.jar\tbinary"])

    def test_only_a_mode_change_is_not_nothing(self):
        self.make_executable("run.sh")
        self.assertEqual(self.since(), "verdict: unread-only")
        self.assertEqual(self.read("unread.txt"), ["run.sh\tmode 100644 -> 100755"])

    def test_unread_file_from_before_the_baseline_stays_listed(self):
        self.save({"wrapper.jar": b"\0\2\3"})
        self.git("tag", "-f", "base")
        self.assertEqual(self.since(), "verdict: nothing-new")
        self.assertEqual(self.read("unread.txt"), ["wrapper.jar\tbinary"])

    def test_new_code_in_a_file_with_a_cyrillic_name_or_a_space(self):
        for name in ("Экран.kt", "my file.kt", "app/[id]/page.tsx"):
            self.save({name: "val x = unsafe()\n"})
            self.assertEqual(self.since(), "verdict: new")
            self.assertIn(f"{name}:1", self.read("positions.new"))

    def test_target_changes_merged_or_rebased_in_are_not_new(self):
        self.on_main({"a.kt": "ONE\ntwo\nthree\n", "wrapper.jar": b"\0\5", "gone.kt": "x\n", "empty": "", "run.sh": None})
        for how in (("merge", "-q", "--no-edit", "-X", "ours", "main"), ("rebase", "-q", "-X", "theirs", "main")):
            self.git("reset", "-q", "--hard", "base")
            self.git(*how)
            self.assertEqual(self.since(), "verdict: nothing-new", how)
            self.assertEqual(self.read("unread.txt"), [], how)
        self.save({"b.kt": "x\n"})
        self.assertEqual(self.since(), "verdict: new")
        self.assertEqual(self.read("positions.new"), ["b.kt:1"])

    def test_changes_that_have_no_line_are_new(self):
        for files, note in (({"pkg/__init__.py": ""}, "pkg/__init__.py\t(empty file added)"),
                            ({"wrapper.jar": None}, "wrapper.jar\t(file deleted)"),
                            ({"run.sh": None, "start.sh": "echo\n"}, "run.sh\t(renamed to start.sh)")):
            self.git("reset", "-q", "--hard", "base")
            self.save(files)
            self.assertEqual(self.since(), "verdict: new", note)
            self.assertEqual((self.read("positions.new"), self.read("removed.new")), ([], [note]))
            self.assertEqual(self.read("positions.txt"), ["a.kt:4"], "nothing added: the full map stays")

    def test_what_the_author_put_back_as_in_the_target_is_new(self):
        """The PR/MR diff no longer shows it, and code pushed after the baseline may have relied on it."""
        self.make_executable("run.sh")
        self.save({"a.kt": "one\nthree\nmine\n", "wrapper.jar": b"\0\2\3", "lost.kt": None})
        self.git("tag", "-f", "base")
        for files, rows in (({"a.kt": "one\ntwo\nthree\nmine\n"}, ["a.kt\t(back as in the target branch) two"]),
                            ({"lost.kt": "x\ny\n"}, ["lost.kt\t(back as in the target branch) x", "lost.kt\t(back as in the target branch) y"]),
                            ({"wrapper.jar": b"\0\1"}, ["wrapper.jar\t(back as in the target branch) binary"])):
            self.git("reset", "-q", "--hard", "base")
            self.save(files)
            self.assertEqual(self.since(), "verdict: new", rows)
            self.assertEqual((self.read("positions.new"), self.read("removed.new")), ([], rows))
        self.git("reset", "-q", "--hard", "base")
        self.git("update-index", "--chmod=-x", "run.sh")
        self.git("commit", "-q", "-m", "mode")
        self.assertEqual(self.since(), "verdict: new")
        self.assertEqual(self.read("removed.new"), ["run.sh\t(back as in the target branch) mode 100755 -> 100644"])

    def test_mode_change_of_the_target_on_a_file_the_author_edited_is_not_new(self):
        self.save({"run.sh": "echo mine\n"})
        self.git("tag", "-f", "base")
        self.git("checkout", "-q", "main")
        self.make_executable("run.sh")
        self.git("checkout", "-q", "feature")
        self.git("merge", "-q", "--no-edit", "main")
        self.assertEqual(self.since(), "verdict: nothing-new")

    def test_submodule_is_seen_whatever_the_settings_say(self):
        """`ignore = all` in .gitmodules comes with the author's branch."""
        def bump(sha):
            self.git("update-index", "--add", "--cacheinfo", f"160000,{sha * 40},lib")
            self.git("commit", "-q", "-m", "bump")
        self.save({".gitmodules": '[submodule "lib"]\n\tpath = lib\n\turl = ./lib\n\tignore = all\n'})
        bump("1")
        self.git("tag", "-f", "base")
        self.git("config", "diff.ignoreSubmodules", "all")
        bump("2")
        self.assertEqual(self.since(), "verdict: new")
        self.assertEqual(self.read("unread.txt"), ["lib\tsubmodule"])

    def test_failed_git_is_a_failure_not_nothing_new(self):
        code, last, _ = self.run_script("since", "--baseline", "f" * 40, "--head", "feature", "--target", "main",
                                        "--spec", "main...feature")
        self.assertEqual(code, 2)
        self.assertTrue(last.startswith("verdict: failed"), last)


class TargetMergeTest(RepoTest):
    """What a merge of the target brought is not the author's; what the author did around it is."""

    def merge(self, *flags):
        self.git("merge", "-q", "--no-edit", *flags, "main")

    def test_a_merge_resolved_against_the_target_is_new(self):
        self.on_main({"a.kt": "one\nTWO\nthree\n"})
        self.merge("-s", "ours")  # the branch's tree is kept: no line of it changed, the target's fix is gone
        self.assertEqual(self.since(), "verdict: new")
        self.assertEqual([r for r in self.read("removed.new") if "undone" in r],
                         ["a.kt\t(the target's change undone by a merge) +two", "a.kt\t(the target's change undone by a merge) -TWO"])

    def test_a_rename_since_the_baseline_is_not_an_undone_target_change(self):
        self.save({"a.kt": "one\nthree\nmine\n"})  # the branch already dropped a line of the file
        self.git("tag", "-f", "base")
        self.git("mv", "a.kt", "b.kt")
        self.git("commit", "-q", "-m", "rename")
        self.assertEqual(self.since(), "verdict: new")
        self.assertEqual([r for r in self.read("removed.new") if "undone" in r], [])

    def test_a_clean_merge_of_the_target_undoes_nothing(self):
        self.on_main({"a.kt": "one\nTWO\nthree\n"})
        self.merge()
        self.assertEqual(self.since(), "verdict: nothing-new")

    def test_a_mode_the_author_put_back_is_new_though_the_target_edited_the_file(self):
        self.make_executable("run.sh")
        self.git("tag", "-f", "base")
        (self.repo / "run.sh").chmod(0o644)  # on disk too, or the next `git add -A` records it as executable again
        self.git("update-index", "--chmod=-x", "run.sh")
        self.git("commit", "-q", "-m", "mode back")
        self.on_main({"run.sh": "echo\necho 2\n"})
        self.merge()
        self.assertEqual(self.since(), "verdict: new")
        self.assertTrue(any(r.startswith("run.sh\t(back as in the target branch) mode") for r in self.read("removed.new")))

    def test_the_target_edits_a_file_the_branch_renamed(self):
        self.git("mv", "lost.kt", "found.kt")
        self.git("commit", "-q", "-m", "rename")
        self.git("tag", "-f", "base")
        self.on_main({"lost.kt": "x\nY\n"})
        self.merge()
        self.assertEqual(self.since(), "verdict: nothing-new")

    def test_a_rename_made_by_the_target(self):
        self.git("checkout", "-q", "main")
        self.git("mv", "lost.kt", "moved.kt")
        self.git("commit", "-q", "-m", "rename")
        self.git("checkout", "-q", "feature")
        self.merge()
        self.assertEqual(self.since(), "verdict: nothing-new")

    def test_the_target_deletes_a_file_without_lines(self):
        self.on_main({"wrapper.jar": None})
        self.merge()
        self.assertEqual(self.since(), "verdict: nothing-new")
        self.assertEqual(self.read("removed.new"), [])


class OwnTest(RepoTest):
    def test_since_still_names_an_unread_file_from_before_the_baseline(self):
        self.save({"wrapper.jar": b"\0\2\3"})
        self.git("tag", "-f", "base")
        self.save({"a.kt": "one\ntwo\nthree\nmine\nmore\n"})
        self.positions("--spec", "base..feature", "--own", "main...feature")
        self.assertEqual(self.read("unread.txt"), ["wrapper.jar\tbinary"])
        self.assertIn("wrapper.jar", self.read("touched.txt"))

    def test_an_untracked_nested_repository_is_unread(self):
        inner = self.repo / "sub" / "inner"
        inner.mkdir(parents=True)
        subprocess.run(["git", "-C", str(inner), "init", "-q"], env=ENV, check=True, capture_output=True)
        (inner / "f.kt").write_text("x\n")
        self.positions("--spec", "HEAD", "--untracked")
        self.assertIn("sub/inner/\tnested repository", self.read("unread.txt"))


if __name__ == "__main__":
    unittest.main()
