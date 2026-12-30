import importlib.util
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "publish-plugin.py"


def load_module():
    spec = importlib.util.spec_from_file_location("publish_plugin", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class PublishPluginTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.repo_root = Path(self.temp_dir.name)
        self.plugin = self.repo_root / "plugins" / "sample"
        (self.plugin / ".claude-plugin").mkdir(parents=True)
        (self.plugin / ".claude-plugin" / "plugin.json").write_text(
            json.dumps({"name": "sample", "version": "1.2.3"}),
            encoding="utf-8",
        )
        (self.repo_root / ".claude-plugin").mkdir()
        (self.repo_root / ".claude-plugin" / "marketplace.json").write_text(
            json.dumps({"plugins": [{"name": "sample", "version": "1.2.3"}]}),
            encoding="utf-8",
        )
        (self.repo_root / "README.md").write_text(
            "#### Other\n\n**Version:** 1.2.3\n\n"
            "#### Sample\n\n**What's New in 1.2.3:** Initial release\n\n"
            "**Status:** Beta | **Version:** 1.2.3\n",
            encoding="utf-8",
        )
        (self.repo_root / "CLAUDE.md").write_text(
            "- **other** (v1.2.3) — x\n- **sample** (v1.2.3) — since 1.2.3\n", encoding="utf-8"
        )
        (self.plugin / "README.md").write_text(
            "**Version:** 1.2.3\n\n## Changelog\n\n### 1.2.3\n- Initial release\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def run_publish(self):
        module = load_module()
        module.REPO_ROOT = str(self.repo_root)
        output = StringIO()
        with patch("sys.argv", ["publish-plugin.py", "sample", "patch"]):
            with redirect_stdout(output):
                module.main()
        return output.getvalue()

    def version(self):
        manifest = self.plugin / ".claude-plugin" / "plugin.json"
        return json.loads(manifest.read_text(encoding="utf-8"))["version"]

    def test_publish_updates_root_claude_marketplace(self):
        self.run_publish()

        marketplace = json.loads(
            (self.repo_root / ".claude-plugin" / "marketplace.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(marketplace["plugins"][0]["version"], "1.2.4")

    def test_publish_updates_codex_manifest_for_dual_target_plugin(self):
        (self.plugin / ".codex-plugin").mkdir()
        (self.plugin / ".codex-plugin" / "plugin.json").write_text(
            json.dumps({"name": "sample", "version": "1.2.3"}),
            encoding="utf-8",
        )

        self.run_publish()

        manifest = json.loads(
            (self.plugin / ".codex-plugin" / "plugin.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(manifest["version"], "1.2.4")

    def test_publish_syncs_bundled_mcp_package_versions(self):
        mcp = self.plugin / "mcp"
        mcp.mkdir()
        (mcp / "package.json").write_text(
            json.dumps({"name": "sample-mcp", "version": "1.2.2"}),
            encoding="utf-8",
        )
        (mcp / "package-lock.json").write_text(
            json.dumps(
                {
                    "name": "sample-mcp",
                    "version": "1.2.2",
                    "packages": {"": {"name": "sample-mcp", "version": "1.2.2"}},
                }
            ),
            encoding="utf-8",
        )

        self.run_publish()

        pkg = json.loads((mcp / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(pkg["version"], "1.2.4")
        lock = json.loads((mcp / "package-lock.json").read_text(encoding="utf-8"))
        self.assertEqual(lock["version"], "1.2.4")
        self.assertEqual(lock["packages"][""]["version"], "1.2.4")

    def test_publish_preserves_historical_plugin_changelog_versions(self):
        self.run_publish()

        readme = (self.plugin / "README.md").read_text(encoding="utf-8")
        self.assertIn("**Version:** 1.2.4", readme)
        self.assertIn("### 1.2.3", readme)

    def test_publish_changes_only_the_version_line_of_its_root_readme_section(self):
        self.run_publish()

        self.assertEqual(
            (self.repo_root / "README.md").read_text(encoding="utf-8"),
            "#### Other\n\n**Version:** 1.2.3\n\n"
            "#### Sample\n\n**What's New in 1.2.3:** Initial release\n\n"
            "**Status:** Beta | **Version:** 1.2.4\n",
        )

    def test_publish_leaves_a_neighbour_with_the_same_version_in_claude_md(self):
        self.run_publish()

        self.assertEqual(
            (self.repo_root / "CLAUDE.md").read_text(encoding="utf-8"),
            "- **other** (v1.2.3) — x\n- **sample** (v1.2.4) — since 1.2.3\n",
        )

    def test_publish_updates_every_version_line_form_of_a_plugin_readme(self):
        forms = {
            "Version: 1.2.3\n\n## What's New in 1.2.3\n": "Version: 1.2.4\n\n## What's New in 1.2.3\n",
            "## Version\n\n1.2.3\n\n### 1.2.3\n": "## Version\n\n1.2.4\n\n### 1.2.3\n",
        }
        manifest = self.plugin / ".claude-plugin" / "plugin.json"
        for before, after in forms.items():
            with self.subTest(before=before):
                manifest.write_text(
                    json.dumps({"name": "sample", "version": "1.2.3"}), encoding="utf-8"
                )
                (self.plugin / "README.md").write_text(before, encoding="utf-8")
                self.run_publish()
                self.assertEqual((self.plugin / "README.md").read_text(encoding="utf-8"), after)

    def test_publish_reports_a_readme_without_a_version_line(self):
        text = "# Sample\n\n## Changelog\n\n### 1.2.3\n"
        (self.plugin / "README.md").write_text(text, encoding="utf-8")

        output = self.run_publish()

        self.assertEqual((self.plugin / "README.md").read_text(encoding="utf-8"), text)
        self.assertIn("no_version_line:\n    - plugins/sample/README.md\n", output)

    def test_publish_bumps_a_manifest_named_differently_from_its_directory(self):
        (self.plugin / ".claude-plugin" / "plugin.json").write_text(
            json.dumps({"name": "sample-plugin", "version": "1.2.3"}), encoding="utf-8"
        )

        self.run_publish()

        self.assertEqual(self.version(), "1.2.4")

    def test_failed_publish_writes_nothing_and_a_rerun_bumps_once(self):
        mcp = self.plugin / "mcp"
        mcp.mkdir()
        (mcp / "package.json").write_text("{broken", encoding="utf-8")
        readme = (self.repo_root / "README.md").read_text(encoding="utf-8")

        with self.assertRaises(ValueError):
            self.run_publish()

        self.assertEqual(self.version(), "1.2.3")
        self.assertEqual((self.repo_root / "README.md").read_text(encoding="utf-8"), readme)
        (mcp / "package.json").write_text('{"version": "1.2.3"}', encoding="utf-8")
        self.run_publish()
        self.assertEqual(self.version(), "1.2.4")

    def test_interrupted_write_does_not_bump_twice(self):
        module_open = open

        def failing_open(path, mode="r", *args, **kwargs):
            if "w" in mode and str(path).endswith("CLAUDE.md"):
                raise OSError("disk full")
            return module_open(path, mode, *args, **kwargs)

        with patch("builtins.open", failing_open), self.assertRaises(OSError):
            self.run_publish()
        self.run_publish()

        self.assertEqual(self.version(), "1.2.4")


if __name__ == "__main__":
    unittest.main()
