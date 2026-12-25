"""The crashlytics MCP launcher must not let firebase-tools scan a repository without Firebase files."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "crashlytics"


def launch(*files):
    """Run the real command from .mcp.json with a stub npx; return the arguments npx received."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        project = tmp_path / "project"
        project.mkdir()
        for name in files:
            (project / name).write_text("{}")
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        npx = bin_dir / "npx"
        npx.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"\n")
        npx.chmod(0o755)
        server = json.loads((PLUGIN / ".mcp.json").read_text())["mcpServers"]["firebase"]
        env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "CLAUDE_PLUGIN_ROOT": "/plugin root"}
        out = subprocess.run([server["command"], *server["args"]], cwd=project, env=env,
                             capture_output=True, text=True, check=True)
        return out.stdout.splitlines()


class CrashlyticsMcpLauncherTest(unittest.TestCase):
    def test_plain_repo_scans_only_the_plugin_folder(self):
        args = launch()
        self.assertEqual(args[args.index("--dir") + 1], "/plugin root")

    def test_firebase_repo_keeps_its_own_directory(self):
        for name in ("firebase.json", ".firebaserc"):
            with self.subTest(name=name):
                args = launch(name)
                self.assertIn("mcp", args)
                self.assertNotIn("--dir", args)

    def test_exposes_what_the_fetcher_calls_and_not_update_environment(self):
        args = launch()
        tools = args[args.index("--tools") + 1].split(",")
        fetcher = (PLUGIN / "agents" / "firebase-fetcher.md").read_text().split("---")[1]
        needed = [t.split("firebase__")[1].strip() for t in fetcher.replace("\n", ",").split(",") if "firebase__" in t]
        self.assertTrue(needed)
        self.assertLessEqual(set(needed), set(tools))
        self.assertNotIn("firebase_update_environment", tools)


if __name__ == "__main__":
    unittest.main()
