"""The repo's pre-push hook, with stand-ins for bats and npx."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


HOOK = Path(__file__).resolve().parents[1] / ".githooks" / "pre-push"
# The only tools on PATH: a real bats or npx on the machine must not run here.
TOOLS = ("bash", "git", "grep", "basename", "tr", "mktemp", "rm", "env")


class PrePushHookTest(unittest.TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.root = Path(temp_dir.name).resolve()
        self.repo = self.root / "repo"
        self.bin = self.root / "bin"
        self.home = self.root / "home"
        for path in (self.repo, self.bin, self.home):
            path.mkdir()
        for tool in TOOLS:
            (self.bin / tool).symlink_to(shutil.which(tool))
        self.git("init", "-q")
        self.base = self.record("README.md")
        self.head = self.record("plugins/obsidian-tracker/README.md")

    def git(self, *args: str) -> str:
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        return subprocess.run(
            ["git", *identity, *args], cwd=self.repo, text=True, capture_output=True, check=True
        ).stdout.strip()

    def record(self, name: str) -> str:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n", encoding="utf-8")
        self.git("add", name)
        self.git("commit", "-q", "--no-verify", "-m", name)
        return self.git("rev-parse", "HEAD")

    def stand_in(self, name: str, script: str) -> None:
        path = self.bin / name
        path.write_text(f"#!/bin/bash\n{script}\n", encoding="utf-8")
        path.chmod(0o755)

    def install_node_modules(self) -> None:
        modules = self.repo / "plugins/obsidian-tracker/mcp/node_modules"
        modules.mkdir(parents=True)
        (modules / ".package-lock.json").write_text("{}", encoding="utf-8")

    def push(self, **env: str):
        return subprocess.run(
            ["bash", str(HOOK), "origin", "url"],
            cwd=self.repo,
            input=f"refs/heads/main {self.head} refs/heads/main {self.base}\n",
            env={**os.environ, "PATH": str(self.bin), "HOME": str(self.home), **env},
            text=True,
            capture_output=True,
        )

    def test_bats_never_sees_the_real_home_or_the_pushed_repository(self):
        self.stand_in("bats", f'echo "home=$HOME git=$GIT_DIR" > "{self.root}/seen"')

        result = self.push(GIT_DIR=str(self.repo / ".git"))

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        home, git_dir = (self.root / "seen").read_text(encoding="utf-8").strip().split(" ")
        self.assertNotIn(home, ("home=", f"home={self.home}"))
        self.assertFalse(Path(home.removeprefix("home=")).exists(), "temporary HOME is left behind")
        self.assertEqual(git_dir, "git=")

    def test_failing_bats_stops_the_push(self):
        self.stand_in("bats", "exit 1")
        self.assertEqual(self.push().returncode, 1)

    def test_skipped_suites_are_not_reported_as_passed(self):
        result = self.push()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("passed", result.stdout)
        self.assertIn("NOT run: bats vitest", result.stdout)

    def test_passed_line_names_only_the_suites_that_ran(self):
        self.install_node_modules()
        self.stand_in("npx", f'echo "$*" > "{self.root}/npx-ran"')

        lines = self.push().stdout.splitlines()

        self.assertEqual((self.root / "npx-ran").read_text(encoding="utf-8"), "vitest run\n")
        self.assertIn("✅ obsidian-tracker tests passed: vitest", lines)
        self.assertIn("⚠️  obsidian-tracker tests NOT run: bats", lines)


if __name__ == "__main__":
    unittest.main()
