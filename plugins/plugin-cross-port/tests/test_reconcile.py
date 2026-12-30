import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
TESTS_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_ROOT))

from helpers import (
    make_cc_marketplace,
    make_cc_plugin,
    make_codex_marketplace,
    make_codex_plugin,
    read_json,
    write_json,
)


def load_module():
    sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location(
        "reconcile", PLUGIN_ROOT / "scripts" / "reconcile.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


reconcile = load_module()


def file_hashes(root: Path) -> dict[str, str]:
    hashes = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            hashes[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


class ReconcileTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def reconciler(self):
        return reconcile.Reconciler(self.repo)

    def test_attach_cc_marketplace_converts_all_plugins_and_preserves_order(self):
        make_cc_marketplace(self.repo, ["two", "one"])
        make_cc_plugin(self.repo, "two")
        make_cc_plugin(self.repo, "one")

        report = self.reconciler().attach_marketplace("claude-code")

        names = [p["name"] for p in read_json(self.repo / ".agents/plugins/marketplace.json")["plugins"]]
        self.assertEqual(report.exit_code, 0)
        self.assertEqual(names, ["two", "one"])
        self.assertTrue((self.repo / "plugins/two/.codex-plugin/plugin.json").exists())
        self.assertTrue((self.repo / "plugins/one/.codex-plugin/plugin.json").exists())

    def test_attach_codex_marketplace_generates_cc_sibling(self):
        make_codex_marketplace(self.repo, ["one"])
        make_codex_plugin(self.repo, "one")

        report = self.reconciler().attach_marketplace("codex")

        names = [p["name"] for p in read_json(self.repo / ".claude-plugin/marketplace.json")["plugins"]]
        self.assertEqual(report.exit_code, 0)
        self.assertEqual(names, ["one"])
        self.assertTrue((self.repo / "plugins/one/.claude-plugin/plugin.json").exists())

    def test_sync_supports_mixed_plugin_sources(self):
        make_cc_marketplace(self.repo, ["one", "two"])
        make_cc_plugin(self.repo, "one")
        make_cc_plugin(self.repo, "two")
        self.reconciler().attach_marketplace("claude-code")

        one_cc = self.repo / "plugins/one/.claude-plugin/plugin.json"
        one_payload = read_json(one_cc)
        one_payload["version"] = "2.0.0"
        write_json(one_cc, one_payload)

        two_state = self.repo / "plugins/two/.plugin-cross-port.json"
        two_state.write_text(
            json.dumps(
                {
                    "version": 2,
                    "plugin": "two",
                    "source_of_truth": "codex",
                    "status": "synced",
                    "manually_maintained": [],
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        two_codex = self.repo / "plugins/two/.codex-plugin/plugin.json"
        two_payload = read_json(two_codex)
        two_payload["version"] = "3.0.0"
        write_json(two_codex, two_payload)

        report = self.reconciler().sync()

        self.assertEqual(report.exit_code, 0)
        self.assertEqual(read_json(self.repo / "plugins/one/.codex-plugin/plugin.json")["version"], "2.0.0")
        self.assertEqual(read_json(self.repo / "plugins/two/.claude-plugin/plugin.json")["version"], "3.0.0")

    def test_codex_first_metadata_updates_canonical_cc_entry(self):
        make_cc_marketplace(self.repo, ["two"])
        make_cc_plugin(self.repo, "two")
        self.reconciler().attach_marketplace("claude-code")
        state = self.repo / "plugins/two/.plugin-cross-port.json"
        state.write_text(
            json.dumps(
                {
                    "version": 2,
                    "plugin": "two",
                    "source_of_truth": "codex",
                    "status": "synced",
                    "manually_maintained": [],
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        codex_manifest = self.repo / "plugins/two/.codex-plugin/plugin.json"
        payload = read_json(codex_manifest)
        payload["version"] = "2.0.0"
        write_json(codex_manifest, payload)

        report = self.reconciler().sync()

        self.assertEqual(report.exit_code, 0)
        entry = read_json(self.repo / ".claude-plugin/marketplace.json")["plugins"][0]
        self.assertEqual(entry["version"], "2.0.0")

    def attach_two(self) -> None:
        make_cc_marketplace(self.repo, ["one", "two"])
        make_cc_plugin(self.repo, "one")
        make_cc_plugin(self.repo, "two")
        self.reconciler().attach_marketplace("claude-code")

    def break_plugin(self, name: str) -> Path:
        manifest = self.repo / f"plugins/{name}/.claude-plugin/plugin.json"
        payload = read_json(manifest)
        payload["capabilities"] = "Read"
        write_json(manifest, payload)
        return manifest

    def test_failed_plugin_leaves_marketplaces_and_state_untouched(self):
        self.attach_two()
        self.break_plugin("two")
        before = file_hashes(self.repo)

        report = self.reconciler().sync()

        self.assertEqual(report.exit_code, 1)
        self.assertEqual(
            {r.name: r.status for r in report.results}, {"one": "synced", "two": "failed"}
        )
        self.assertEqual(file_hashes(self.repo), before)

    def test_failed_sync_keeps_the_codex_side_of_a_newly_excluded_plugin(self):
        self.attach_two()
        state_path = self.repo / ".plugin-cross-port.marketplace.json"
        state = read_json(state_path)
        state["codex_exclude"] = ["one"]
        write_json(state_path, state)
        self.break_plugin("two")
        before = file_hashes(self.repo)

        self.assertEqual(self.reconciler().sync().exit_code, 1)
        self.assertEqual(file_hashes(self.repo), before)

    def test_failed_plugin_keeps_its_manually_maintained_list(self):
        self.attach_two()
        state_path = self.repo / "plugins/two/.plugin-cross-port.json"
        state = read_json(state_path)
        state["manually_maintained"] = ["skills/generated-from-commands/main/SKILL.md"]
        write_json(state_path, state)
        self.break_plugin("two")

        self.assertEqual(self.reconciler().sync().exit_code, 1)
        self.assertEqual(
            read_json(state_path)["manually_maintained"],
            ["skills/generated-from-commands/main/SKILL.md"],
        )

    def test_failed_attach_keeps_what_another_plugin_maintains_by_hand(self):
        self.attach_two()
        manifest = self.repo / "plugins/one/.codex-plugin/plugin.json"
        write_json(manifest, {"name": "one", "version": "by hand"})
        state_path = self.repo / "plugins/one/.plugin-cross-port.json"
        state = read_json(state_path)
        state["manually_maintained"] = [".codex-plugin/plugin.json"]
        write_json(state_path, state)
        self.break_plugin("two")

        self.assertEqual(self.reconciler().attach_marketplace("claude-code").exit_code, 1)
        self.assertEqual(read_json(manifest)["version"], "by hand")
        self.assertEqual(
            read_json(state_path)["manually_maintained"], [".codex-plugin/plugin.json"]
        )

    def test_failed_restore_keeps_the_only_copy_and_names_it(self):
        self.attach_two()
        self.break_plugin("two")
        plugin = (self.repo / "plugins/two").resolve()
        (plugin / "wip.md").write_text("draft\n", encoding="utf-8")
        copytree = shutil.copytree

        def disk_full(source, target, *args, **options):
            if Path(target) == plugin:
                raise OSError("disk full")
            return copytree(source, target, *args, **options)

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(tempfile, "tempdir", directory):
                with patch.object(shutil, "copytree", disk_full):
                    with self.assertRaises(RuntimeError) as caught:
                        self.reconciler().sync()
            copies = list(Path(directory).glob("*/two/wip.md"))
            self.assertEqual(len(copies), 1)
            self.assertIn(str(copies[0].parent), str(caught.exception))

    def test_failed_plugin_keeps_its_symlinks(self):
        self.attach_two()
        plugin = self.repo / "plugins/two"
        (plugin / "real.md").write_text("text\n", encoding="utf-8")
        (plugin / "link.md").symlink_to("real.md")
        (plugin / "dangling.md").symlink_to("missing.md")
        self.break_plugin("two")

        self.assertEqual(self.reconciler().sync().exit_code, 1)
        self.assertTrue((plugin / "link.md").is_symlink())
        self.assertTrue((plugin / "dangling.md").is_symlink())

    def test_failed_attach_writes_no_marketplace_or_state(self):
        make_cc_marketplace(self.repo, ["one", "two"])
        make_cc_plugin(self.repo, "one")
        (self.repo / "plugins/two").mkdir(parents=True)

        report = self.reconciler().attach_marketplace("claude-code")

        self.assertEqual(report.exit_code, 1)
        self.assertFalse((self.repo / ".agents/plugins/marketplace.json").exists())
        self.assertFalse((self.repo / ".plugin-cross-port.marketplace.json").exists())
        self.assertEqual(list((self.repo / "plugins/two").iterdir()), [])

    def test_failed_codex_first_attach_reports_the_plugin(self):
        make_codex_marketplace(self.repo, ["one", "two"])
        make_codex_plugin(self.repo, "one")
        (self.repo / "plugins/two").mkdir(parents=True)

        report = self.reconciler().attach_marketplace("codex")

        failed = [r.name for r in report.results if r.status == "failed"]
        self.assertEqual(report.exit_code, 1)
        self.assertEqual(failed, ["two"])
        self.assertFalse((self.repo / ".claude-plugin/marketplace.json").exists())

    def test_removed_entry_with_a_directory_fails_without_changes(self):
        self.attach_two()
        marketplace = self.repo / ".claude-plugin/marketplace.json"
        payload = read_json(marketplace)
        payload["plugins"] = payload["plugins"][:1]
        write_json(marketplace, payload)
        before = file_hashes(self.repo)

        report = self.reconciler().sync()

        self.assertEqual(report.exit_code, 1)
        self.assertEqual([(r.name, r.status) for r in report.results], [("two", "failed")])
        self.assertIn("plugins/two", report.results[0].error)
        self.assertEqual(file_hashes(self.repo), before)

    def test_removed_entry_without_a_directory_leaves_the_state(self):
        self.attach_two()
        marketplace = self.repo / ".claude-plugin/marketplace.json"
        payload = read_json(marketplace)
        payload["plugins"] = payload["plugins"][:1]
        write_json(marketplace, payload)
        shutil.rmtree(self.repo / "plugins/two")

        report = self.reconciler().sync()

        self.assertEqual(report.exit_code, 0)
        state = read_json(self.repo / ".plugin-cross-port.marketplace.json")
        self.assertEqual(list(state["plugins"]), ["one"])

    def test_snapshots_do_not_outlive_the_sync(self):
        self.attach_two()
        self.break_plugin("two")
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(tempfile, "tempdir", directory):
                report = self.reconciler().sync()
                left = [path.name for path in Path(directory).iterdir()]
        self.assertEqual([r.status for r in report.results], ["synced", "failed"])
        self.assertEqual(left, [])

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs a file that cannot be copied")
    def test_a_snapshot_that_could_not_be_made_is_removed(self):
        self.attach_two()
        os.mkfifo(self.repo / "plugins/two/pipe")
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(tempfile, "tempdir", directory):
                with self.assertRaises(shutil.Error):
                    self.reconciler().sync()
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_check_does_not_write_through_an_absolute_symlink(self):
        self.attach_two()
        manifest = self.repo / "plugins/one/.codex-plugin/plugin.json"
        real = self.repo / "real.json"
        real.write_text("mine\n", encoding="utf-8")
        manifest.unlink()
        manifest.symlink_to(real.resolve())

        self.assertEqual(self.reconciler().check().exit_code, 1)
        self.assertEqual(real.read_text(encoding="utf-8"), "mine\n")

    def test_check_ignores_node_modules_and_dangling_links(self):
        self.attach_two()
        modules = self.repo / "plugins/one/mcp/node_modules/dep"
        modules.mkdir(parents=True)
        (modules / "index.js").write_text("x\n", encoding="utf-8")
        (self.repo / "dangling").symlink_to("missing")
        copied = []
        copies = []
        copytree = shutil.copytree

        def spy(source, target, *args, **options):
            result = copytree(source, target, *args, **options)
            if Path(source) == self.repo.resolve():
                copies.append(target)
                copied.extend(Path(target).rglob("node_modules"))
            return result

        with patch.object(shutil, "copytree", spy):
            report = self.reconciler().check()

        self.assertEqual((report.exit_code, report.changed_paths), (0, []))
        self.assertEqual([r.name for r in report.results], ["one", "two"])
        self.assertEqual((len(copies), copied), (1, []))

    def test_check_fails_when_marketplace_and_manifest_versions_differ(self):
        self.attach_two()
        marketplace = self.repo / ".claude-plugin/marketplace.json"
        payload = read_json(marketplace)
        payload["plugins"][1]["version"] = "1.0.1"
        write_json(marketplace, payload)

        report = self.reconciler().check()

        self.assertEqual(report.exit_code, 1)
        failed = [r for r in report.results if r.status == "failed"]
        self.assertEqual([r.name for r in failed], ["two"])
        self.assertIn("1.0.1", failed[0].error)

    def test_check_skips_entries_hosted_elsewhere(self):
        self.attach_two()
        marketplace = self.repo / ".claude-plugin/marketplace.json"
        payload = read_json(marketplace)
        payload["plugins"].append(
            {"name": "far", "version": "9.0.0", "source": {"source": "github", "repo": "a/b"}}
        )
        write_json(marketplace, payload)
        state_path = self.repo / ".plugin-cross-port.marketplace.json"
        state = read_json(state_path)
        state["codex_exclude"] = ["far"]
        write_json(state_path, state)

        report = self.reconciler().check()

        self.assertEqual(report.exit_code, 0)
        self.assertEqual([r.name for r in report.results], ["one", "two"])

    def test_check_compares_versions_of_plugins_without_a_codex_side(self):
        self.attach_two()
        state_path = self.repo / ".plugin-cross-port.marketplace.json"
        state = read_json(state_path)
        state["codex_exclude"] = ["two"]
        write_json(state_path, state)
        self.reconciler().sync()
        manifest = self.repo / "plugins/two/.claude-plugin/plugin.json"
        payload = read_json(manifest)
        payload["version"] = "1.0.1"
        write_json(manifest, payload)

        self.assertEqual(self.reconciler().check().exit_code, 1)

    def test_check_reports_stale_output_without_writes(self):
        make_cc_marketplace(self.repo, ["one"])
        make_cc_plugin(self.repo, "one")
        self.reconciler().attach_marketplace("claude-code")
        generated = self.repo / "plugins/one/.codex-plugin/plugin.json"
        payload = read_json(generated)
        payload["version"] = "stale"
        write_json(generated, payload)
        before = file_hashes(self.repo)

        report = self.reconciler().check()

        self.assertEqual(report.exit_code, 1)
        self.assertEqual(file_hashes(self.repo), before)

    def test_check_ignores_generated_at_only_plugin_state_changes(self):
        make_cc_marketplace(self.repo, ["one"])
        make_cc_plugin(self.repo, "one")
        self.reconciler().attach_marketplace("claude-code")
        state_path = self.repo / "plugins/one/.plugin-cross-port.json"
        state = read_json(state_path)
        state["generated_at"] = "2000-01-01T00:00:00+00:00"
        write_json(state_path, state)
        before = file_hashes(self.repo)

        report = self.reconciler().check()

        self.assertEqual(report.exit_code, 0)
        self.assertEqual(file_hashes(self.repo), before)

    def test_codex_exclude_skips_generation_and_removes_artifacts(self):
        make_cc_marketplace(self.repo, ["one", "two"])
        make_cc_plugin(self.repo, "one")
        make_cc_plugin(self.repo, "two")
        self.reconciler().attach_marketplace("claude-code")
        self.assertTrue((self.repo / "plugins/two/.codex-plugin/plugin.json").exists())

        state_path = self.repo / ".plugin-cross-port.marketplace.json"
        state = read_json(state_path)
        state["codex_exclude"] = ["two"]
        write_json(state_path, state)

        report = self.reconciler().sync()

        self.assertEqual(report.exit_code, 0)
        self.assertFalse((self.repo / "plugins/two/.codex-plugin").exists())
        codex_names = [
            p["name"]
            for p in read_json(self.repo / ".agents/plugins/marketplace.json")["plugins"]
        ]
        self.assertNotIn("two", codex_names)
        self.assertIn("one", codex_names)
        self.assertTrue((self.repo / "plugins/one/.codex-plugin/plugin.json").exists())
        # CC side of the excluded plugin is left intact; cross-port marker removed
        self.assertTrue((self.repo / "plugins/two/.claude-plugin/plugin.json").exists())
        self.assertFalse((self.repo / "plugins/two/.plugin-cross-port.json").exists())

    def test_skills_authored_skips_command_and_agent_generation(self):
        make_cc_marketplace(self.repo, ["one"])
        make_cc_plugin(self.repo, "one")
        command = self.repo / "plugins/one/commands/do.md"
        command.parent.mkdir(parents=True, exist_ok=True)
        command.write_text("---\ndescription: Do\n---\n\nbody\n", encoding="utf-8")
        agent = self.repo / "plugins/one/agents/helper.md"
        agent.parent.mkdir(parents=True, exist_ok=True)
        agent.write_text("---\nname: helper\ndescription: Helps\n---\n\nbody\n", encoding="utf-8")
        self.reconciler().attach_marketplace("claude-code")
        generated = self.repo / "plugins/one/skills/generated-from-commands/do/SKILL.md"
        self.assertTrue(generated.exists())
        self.assertTrue((self.repo / "plugins/one/skills/generated-from-agents/helper/SKILL.md").exists())

        state_path = self.repo / ".plugin-cross-port.marketplace.json"
        state = read_json(state_path)
        state["skills_authored"] = ["one"]
        write_json(state_path, state)

        report = self.reconciler().sync()

        self.assertEqual(report.exit_code, 0)
        self.assertFalse((self.repo / "plugins/one/skills/generated-from-commands").exists())
        # hand-authored Codex skills replace the agents too: no agent skills beside them
        self.assertFalse((self.repo / "plugins/one/skills/generated-from-agents").exists())
        # manifest + marketplace entry are still synced for an authored plugin
        self.assertTrue((self.repo / "plugins/one/.codex-plugin/plugin.json").exists())
        names = [
            p["name"]
            for p in read_json(self.repo / ".agents/plugins/marketplace.json")["plugins"]
        ]
        self.assertIn("one", names)


if __name__ == "__main__":
    unittest.main()
