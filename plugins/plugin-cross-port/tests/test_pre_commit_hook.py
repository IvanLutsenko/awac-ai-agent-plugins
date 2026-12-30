import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PLUGIN_ROOT.parents[1]
TESTS_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_ROOT))

from helpers import make_cc_marketplace, make_cc_plugin, read_json, write_json


class PreCommitHookTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp_dir.name)
        self.git_run("git", "init")
        self.git_run("git", "config", "user.email", "test@example.com")
        self.git_run("git", "config", "user.name", "Tester")
        self.install_cross_port()
        self.install_hook()

    def tearDown(self):
        self.temp_dir.cleanup()

    def git_run(self, *args: str, check: bool = True):
        return subprocess.run(
            args,
            cwd=self.repo,
            text=True,
            capture_output=True,
            check=check,
        )

    def install_cross_port(self):
        scripts = self.repo / "plugins/plugin-cross-port/scripts"
        shutil.copytree(PLUGIN_ROOT / "scripts", scripts)

    def install_hook(self):
        hooks = self.repo / ".githooks"
        hooks.mkdir()
        shutil.copy(REPO_ROOT / ".githooks/pre-commit", hooks / "pre-commit")
        (hooks / "pre-commit").chmod(0o755)
        self.git_run("git", "config", "core.hooksPath", ".githooks")

    def attach_baseline(self, names=("one",)):
        make_cc_marketplace(self.repo, list(names))
        for name in names:
            make_cc_plugin(self.repo, name)
        result = self.git_run(
            sys.executable,
            "plugins/plugin-cross-port/scripts/cross_port.py",
            "--repo-root",
            ".",
            "marketplace",
            "attach",
            "--source",
            "claude-code",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.git_run("git", "add", "-A")
        self.git_run("git", "commit", "--no-verify", "-m", "baseline")

    def staged_names(self, *extra: str) -> list[str]:
        result = self.git_run("git", "diff", "--cached", "--name-only", *extra)
        return result.stdout.splitlines()

    def test_authoritative_side_edit_runs_changed_only_sync(self):
        self.attach_baseline()
        command = self.repo / "plugins/one/commands/main.md"
        command.parent.mkdir(exist_ok=True)
        command.write_text("---\ndescription: Main\n---\n\nBody\n", encoding="utf-8")
        self.git_run("git", "add", "plugins/one/commands/main.md")

        result = self.git_run(".githooks/pre-commit", check=False)

        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn(
            "plugins/one/skills/generated-from-commands/main/SKILL.md",
            self.staged_names(),
        )

    def test_generated_side_edit_is_rejected(self):
        self.attach_baseline()
        generated = self.repo / "plugins/one/.codex-plugin/plugin.json"
        payload = read_json(generated)
        payload["version"] = "manual"
        write_json(generated, payload)
        self.git_run("git", "add", "plugins/one/.codex-plugin/plugin.json")

        result = self.git_run(".githooks/pre-commit", check=False)

        self.assertEqual(result.returncode, 1)
        self.assertIn("Source of truth: claude-code", result.stdout + result.stderr)

    def test_consistent_new_generated_side_is_allowed(self):
        # Simulate a repo whose HEAD lacks a plugin's generated side (as happens
        # when attaching plugins that were never dual-target before). Regenerating
        # it and staging the new file must not be rejected: it matches reconcile.
        self.attach_baseline(("one", "two"))
        shutil.rmtree(self.repo / "plugins/two/.codex-plugin")
        self.git_run("git", "add", "-A")
        self.git_run("git", "commit", "--no-verify", "-m", "drop two codex side")

        regenerate = self.git_run(
            sys.executable,
            "plugins/plugin-cross-port/scripts/cross_port.py",
            "--repo-root",
            ".",
            "marketplace",
            "sync",
        )
        self.assertEqual(regenerate.returncode, 0, regenerate.stderr)
        self.git_run("git", "add", "plugins/two/.codex-plugin/plugin.json")

        result = self.git_run(".githooks/pre-commit", check=False)

        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def run_hook(self, expected: int = 0):
        result = self.git_run(".githooks/pre-commit", check=False)
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
        return result

    def write_command(self, plugin: str, name: str, body: str = "Body") -> Path:
        command = self.repo / f"plugins/{plugin}/commands/{name}.md"
        command.parent.mkdir(exist_ok=True)
        command.write_text(f"---\ndescription: {name}\n---\n\n{body}\n", encoding="utf-8")
        return command

    def test_only_sync_output_is_staged(self):
        self.attach_baseline(("one", "two"))
        for name in ("one", "two"):
            (self.repo / f"plugins/{name}/README.md").write_text("docs\n", encoding="utf-8")
        self.write_command("one", "main")
        self.git_run("git", "add", "plugins/one/README.md", "plugins/one/commands")
        (self.repo / "plugins/one/.codex-plugin/draft.md").write_text("draft\n", encoding="utf-8")
        (self.repo / ".env.scratch").write_text("SECRET=1\n", encoding="utf-8")
        (self.repo / "notes").mkdir()
        (self.repo / "notes/private.txt").write_text("private\n", encoding="utf-8")
        (self.repo / "plugins/one/draft.md").write_text("draft\n", encoding="utf-8")

        self.run_hook()

        self.assertEqual(
            self.staged_names(),
            [
                "plugins/one/.plugin-cross-port.json",
                "plugins/one/README.md",
                "plugins/one/commands/main.md",
                "plugins/one/skills/generated-from-commands/main/SKILL.md",
            ],
        )

    def test_unstaged_canonical_marketplace_edit_stays_unstaged(self):
        self.attach_baseline()
        marketplace = self.repo / ".claude-plugin/marketplace.json"
        payload = read_json(marketplace)
        payload["description"] = "half done"
        marketplace.write_text(json.dumps(payload), encoding="utf-8")
        (self.repo / "plugins/one/README.md").write_text("docs\n", encoding="utf-8")
        self.git_run("git", "add", "plugins/one/README.md")

        self.run_hook()

        self.assertEqual(self.staged_names(), ["plugins/one/README.md"])

    def test_output_of_another_plugins_unstaged_source_is_not_staged(self):
        self.attach_baseline(("one", "two"))
        self.write_command("two", "draft", "half done")
        marketplace = self.repo / ".claude-plugin/marketplace.json"
        payload = read_json(marketplace)
        payload["description"] = "new"
        write_json(marketplace, payload)
        self.git_run("git", "add", ".claude-plugin/marketplace.json")

        self.run_hook()

        self.assertEqual(self.staged_names(), [".claude-plugin/marketplace.json"])

    def test_docs_edit_does_not_pull_in_an_unstaged_version_bump(self):
        self.attach_baseline()
        manifest = self.repo / "plugins/one/.claude-plugin/plugin.json"
        payload = read_json(manifest)
        payload["version"] = "2.0.0"
        write_json(manifest, payload)
        (self.repo / "plugins/one/README.md").write_text("docs\n", encoding="utf-8")
        self.git_run("git", "add", "plugins/one/README.md")

        self.run_hook()

        self.assertEqual(self.staged_names(), ["plugins/one/README.md"])

    def test_partly_staged_sources_are_rejected(self):
        self.attach_baseline()
        self.write_command("one", "main")
        self.git_run("git", "add", "plugins/one/commands/main.md")
        self.write_command("one", "draft", "half done")

        result = self.run_hook(expected=1)

        self.assertIn("plugins/one/commands/draft.md", result.stdout)
        self.assertEqual(self.staged_names(), ["plugins/one/commands/main.md"])

    def test_partly_staged_canonical_marketplace_is_rejected(self):
        self.attach_baseline()
        marketplace = self.repo / ".claude-plugin/marketplace.json"
        payload = read_json(marketplace)
        payload["description"] = "ready"
        write_json(marketplace, payload)
        self.git_run("git", "add", ".claude-plugin/marketplace.json")
        payload["owner"] = {"name": "half done"}
        write_json(marketplace, payload)

        result = self.run_hook(expected=1)

        self.assertIn(".claude-plugin/marketplace.json has unstaged changes", result.stdout)

    def test_unstaged_entry_removal_stays_out_of_the_codex_marketplace(self):
        self.attach_baseline(("one", "two"))
        marketplace = self.repo / ".claude-plugin/marketplace.json"
        payload = read_json(marketplace)
        payload["plugins"] = payload["plugins"][:1]
        write_json(marketplace, payload)
        self.write_command("one", "main")
        self.git_run("git", "add", "plugins/one/commands/main.md")

        self.run_hook()

        self.assertNotIn(".agents/plugins/marketplace.json", self.staged_names())

    def test_canonical_marketplace_rewritten_by_sync_is_staged(self):
        self.attach_baseline()
        state_path = self.repo / "plugins/one/.plugin-cross-port.json"
        state = read_json(state_path)
        state["source_of_truth"] = "codex"
        write_json(state_path, state)
        manifest = self.repo / "plugins/one/.codex-plugin/plugin.json"
        payload = read_json(manifest)
        payload["version"] = "2.0.0"
        write_json(manifest, payload)
        self.git_run("git", "add", "plugins/one")

        self.run_hook()

        staged = self.staged_names()
        self.assertIn(".claude-plugin/marketplace.json", staged)
        self.assertIn("plugins/one/.claude-plugin/plugin.json", staged)

    def test_manually_maintained_draft_stays_unstaged(self):
        self.attach_baseline()
        relative = "skills/generated-from-commands/main/SKILL.md"
        command = self.repo / "plugins/one/commands/main.md"
        command.parent.mkdir()
        command.write_text("---\ndescription: Main\n---\n\nBody\n", encoding="utf-8")
        skill = self.repo / "plugins/one" / relative
        skill.parent.mkdir(parents=True)
        skill.write_text("by hand\n", encoding="utf-8")
        state_path = self.repo / "plugins/one/.plugin-cross-port.json"
        state = read_json(state_path)
        state["manually_maintained"] = [relative, "skills/generated-from-commands/n.local.md"]
        write_json(state_path, state)
        (self.repo / ".gitignore").write_text("*.local.md\n", encoding="utf-8")
        (self.repo / "plugins/one/skills/generated-from-commands/n.local.md").write_text("n\n")
        self.git_run("git", "add", "-A")
        self.git_run("git", "commit", "--no-verify", "-m", "maintained skill")
        skill.write_text("by hand, half done\n", encoding="utf-8")
        (self.repo / "plugins/one/README.md").write_text("docs\n", encoding="utf-8")
        self.git_run("git", "add", "plugins/one/README.md")

        self.run_hook()

        self.assertNotIn(f"plugins/one/{relative}", self.staged_names())

    def test_generated_skill_of_a_deleted_command_is_staged_as_deleted(self):
        self.attach_baseline()
        command = self.repo / "plugins/one/commands/main.md"
        command.parent.mkdir()
        command.write_text("---\ndescription: Main\n---\n\nBody\n", encoding="utf-8")
        self.git_run("git", "add", "plugins/one/commands/main.md")
        self.run_hook()
        self.git_run("git", "commit", "--no-verify", "-m", "command")
        self.git_run("git", "rm", "-q", "plugins/one/commands/main.md")

        self.run_hook()

        self.assertIn(
            "plugins/one/skills/generated-from-commands/main/SKILL.md",
            self.staged_names("--diff-filter=D"),
        )

    def test_artifacts_of_an_excluded_plugin_are_staged_as_deleted(self):
        self.attach_baseline(("one", "two"))
        state_path = self.repo / ".plugin-cross-port.marketplace.json"
        state = read_json(state_path)
        state["codex_exclude"] = ["two"]
        write_json(state_path, state)
        (self.repo / "plugins/two/README.md").write_text("docs\n", encoding="utf-8")
        self.git_run("git", "add", "plugins/two/README.md")

        self.run_hook()

        deleted = self.staged_names("--diff-filter=D")
        self.assertIn("plugins/two/.codex-plugin/plugin.json", deleted)
        self.assertIn("plugins/two/.plugin-cross-port.json", deleted)

    def test_artifacts_of_an_excluded_plugin_missing_from_the_state_are_staged(self):
        self.attach_baseline(("one", "two"))
        state_path = self.repo / ".plugin-cross-port.marketplace.json"
        state = read_json(state_path)
        state["codex_exclude"] = ["two"]
        del state["plugins"]["two"]
        write_json(state_path, state)
        (self.repo / "plugins/two/README.md").write_text("docs\n", encoding="utf-8")
        self.git_run("git", "add", "plugins/two/README.md")

        self.run_hook()

        self.assertIn(
            "plugins/two/.codex-plugin/plugin.json", self.staged_names("--diff-filter=D")
        )

    def rename_entry(self, old: str, new: str) -> None:
        marketplace = self.repo / ".claude-plugin/marketplace.json"
        payload = read_json(marketplace)
        for entry in payload["plugins"]:
            if entry["name"] == old:
                entry["name"] = new
        write_json(marketplace, payload)
        self.git_run("git", "add", ".claude-plugin/marketplace.json")

    def test_renamed_entry_fails_and_changes_nothing_on_disk(self):
        self.attach_baseline(("one", "two"))
        draft = self.repo / "plugins/one/wip.md"
        draft.write_text("draft\n", encoding="utf-8")
        self.rename_entry("one", "uno")

        result = self.run_hook(expected=1)

        self.assertIn("plugins/one", result.stdout + result.stderr)
        self.assertTrue(draft.exists())
        self.assertEqual(self.staged_names(), [".claude-plugin/marketplace.json"])
        self.assertEqual(
            self.git_run("git", "status", "--porcelain").stdout.splitlines(),
            ["M  .claude-plugin/marketplace.json", "?? plugins/one/wip.md"],
        )

    def test_entry_removed_with_its_directory_is_staged_as_deleted(self):
        self.attach_baseline(("one", "two"))
        marketplace = self.repo / ".claude-plugin/marketplace.json"
        payload = read_json(marketplace)
        payload["plugins"] = [entry for entry in payload["plugins"] if entry["name"] != "one"]
        write_json(marketplace, payload)
        self.git_run("git", "add", ".claude-plugin/marketplace.json")
        shutil.rmtree(self.repo / "plugins/one")

        self.run_hook()

        self.assertIn(
            "plugins/one/.claude-plugin/plugin.json", self.staged_names("--diff-filter=D")
        )
        state = read_json(self.repo / ".plugin-cross-port.marketplace.json")
        self.assertNotIn("one", state["plugins"])

    def test_failed_sync_does_not_leak_into_the_next_commit(self):
        self.attach_baseline(("one", "two"))
        manifest = self.repo / "plugins/one/.claude-plugin/plugin.json"
        original = manifest.read_text(encoding="utf-8")
        payload = read_json(manifest)
        payload["capabilities"] = "Read"
        write_json(manifest, payload)
        self.git_run("git", "add", str(manifest))
        self.run_hook(expected=1)
        manifest.write_text(original, encoding="utf-8")
        self.git_run("git", "add", str(manifest))
        (self.repo / "plugins/two/README.md").write_text("docs\n", encoding="utf-8")
        self.git_run("git", "add", "plugins/two/README.md")

        self.run_hook()

        self.assertEqual(self.staged_names(), ["plugins/two/README.md"])
        self.assertEqual(self.git_run("git", "diff", "--name-only").stdout, "")


class InstallHookCommandTest(unittest.TestCase):
    def test_hook_text_survives_argument_substitution(self):
        # Claude Code replaces $1 in a command file with a word the user typed.
        # It leaves the simple awk form '{print $2}' alone, so only that one is allowed.
        text = (PLUGIN_ROOT / "commands" / "install-hook.md").read_text(encoding="utf-8")
        hook = text[text.index("#!/bin/bash"):].split("\n```", 1)[0]
        self.assertNotRegex(hook.replace("'{print $2}'", ""), r"\$\d")
        checked = subprocess.run(["bash", "-n"], input=hook, text=True, capture_output=True)
        self.assertEqual(checked.returncode, 0, checked.stderr)


if __name__ == "__main__":
    unittest.main()
