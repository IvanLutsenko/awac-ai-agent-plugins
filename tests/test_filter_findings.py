"""filter-findings.py through main(): what the review actually runs, exit code included."""
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / "plugins/combined-review/scripts/filter-findings.py"
)
spec = importlib.util.spec_from_file_location("filter_findings", SCRIPT_PATH)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

CODE = "import x\n\nconst url = '/app/service'\nexport const getFx = createEffect(load)\n"


class FilterTest(unittest.TestCase):
    """Real files: the point of the script is that a human can re-run it and get the same verdicts."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "tree"
        self.scratch = Path(tmp.name)

    def run_main(self, findings, touched=("src/foo.ts",), positions=None, only_removed=()):
        """-> ([(verdict, path, line)], exit code). Lines 3 and 4 of every `touched` file are in the map."""
        for name in touched:
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(CODE, encoding="utf-8")
        if positions is None:
            positions = "".join(f"{name}:{n}\n" for name in touched for n in (3, 4))
        (self.scratch / "positions.txt").write_text(positions, encoding="utf-8")
        (self.scratch / "findings.txt").write_text(findings, encoding="utf-8")
        argv = ["x", "--findings", str(self.scratch / "findings.txt"), "--positions", str(self.scratch / "positions.txt"),
                "--root", str(self.root), "--json"]
        if only_removed:
            (self.scratch / "touched.txt").write_text("\n".join([*touched, *only_removed]) + "\n", encoding="utf-8")
            argv += ["--touched", str(self.scratch / "touched.txt")]
        out = io.StringIO()
        with patch.object(sys, "argv", argv), redirect_stdout(out):
            code = module.main()
        self.out = out.getvalue()
        if not self.out.startswith("["):
            return self.out, code
        rows, _ = json.JSONDecoder().raw_decode(self.out)
        return [(r["verdict"], r.get("path"), r.get("line")) for r in rows], code

    def one(self, finding, **kw):
        rows, code = self.run_main(finding, **kw)
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(code, 1 if rows[0][0] == "unparsed" else 0)
        return rows[0]

    def test_line_in_the_map_is_kept(self):
        for form in ("- [info] src/foo.ts:4 - effect", "1. `src/foo.ts:4` - effect [source: code-reviewer]"):
            self.assertEqual(self.one(form), ("keep", "src/foo.ts", "4"), form)

    def test_wrong_line_is_reanchored_by_the_quoted_code(self):
        # 120 is a position inside the saved .diff, not a line of this 4-line file
        self.assertEqual(self.one("- [info] src/foo.ts:120 - `getFx` has no `.fail`"), ("moved", "src/foo.ts", "4"))

    def test_wrong_line_that_nothing_places_is_dropped(self):
        for why in ("something", "`import x` here"):  # no quote; a quote of an untouched line
            self.assertEqual(self.one(f"- [info] src/foo.ts:120 - {why}"), ("drop", "src/foo.ts", "120"))

    def test_untouched_file_is_dropped(self):
        self.assertEqual(self.one("- [info] src/other.ts:2 - `import x`"), ("drop", "src/other.ts", "2"))

    def test_unparsable_line_is_counted_and_fails_the_run(self):
        for text in ("- everything looks fine", "Step 5:42 findings were collected"):
            self.assertEqual(self.one(text)[0], "unparsed")

    def test_empty_position_map_stops_filtering(self):
        out, code = self.run_main("- src/foo.ts:4 - x", positions="")
        self.assertEqual(code, 1)
        self.assertIn("POSITION MAP EMPTY", out)

    def test_paths_a_pattern_cannot_guess_are_found_by_the_map(self):
        for path in ("src/my file.kt", "my file.kt", "src/Экран входа.kt", "Экран.kt", "app/[id]/page.tsx",
                     "app/(auth)/[...slug]/page.tsx", "Makefile", " leading.kt"):
            for form in (f"- [critical] {path}:4 - crash", f"1. `{path}:4` - crash"):
                self.assertEqual(self.one(form, touched=(path,)), ("keep", path, "4"), form)
            self.assertEqual(self.one(f"1. `{path}:120` - `getFx` has no handler", touched=(path,)),
                             ("moved", path, "4"), path)

    def test_file_that_only_lost_lines_keeps_its_name_and_says_where_to_look(self):
        for path in ("src/my file.kt", "app/[id]/page.tsx", "src/Экран.kt"):
            self.assertEqual(self.one(f"- [critical] ./{path}:4 - guard dropped", only_removed=(path,)), ("drop", path, "4"))
            self.assertIn("`-` lines", self.out)
            self.assertNotIn("untouched", self.out)

    def test_dot_slash_and_absolute_paths_are_the_same_file(self):
        for prefix in ("./", f"{self.root}/", f"{self.root.resolve()}/"):
            self.assertEqual(self.one(f"- [info] {prefix}src/foo.ts:4 - x"), ("keep", "src/foo.ts", "4"), prefix)

    def test_a_touched_name_inside_an_untouched_path_is_not_a_match(self):
        for untouched in ("app/[id]/page.tsx", "src/page.tsx", "old-page.tsx"):
            self.assertEqual(self.one(f"- [info] {untouched}:4 - x", touched=("page.tsx",))[0], "drop", untouched)

    def test_the_finding_is_about_the_first_file_it_names(self):
        """A second path is evidence, however long its name is."""
        both = ("a.ts", "src/deep/long/caller.ts")
        self.assertEqual(self.one("- [info] a.ts:4 - breaks `src/deep/long/caller.ts:3`", touched=both), ("keep", "a.ts", "4"))
        self.assertEqual(self.one("- [info] src/other.ts:4 - called from a.ts:3", touched=both)[:2], ("drop", "src/other.ts"))

    def test_longer_of_two_paths_at_one_place_wins(self):
        self.assertEqual(self.one("- [info] my file.kt:4 - x", touched=("file.kt", "my file.kt")), ("keep", "my file.kt", "4"))


if __name__ == "__main__":
    unittest.main()
