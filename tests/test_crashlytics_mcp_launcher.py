"""The crashlytics MCP launcher must not let firebase-tools scan a repository without Firebase files."""
import json
import os
import subprocess
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "crashlytics"


def launch(tmp_path, *files):
    """Run the real command from .mcp.json with a stub npx; return the arguments npx received."""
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
    out = subprocess.run([server["command"], *server["args"]], cwd=project, env=env, capture_output=True, text=True, check=True)
    return out.stdout.splitlines()


def test_plain_repo_scans_only_the_plugin_folder(tmp_path):
    args = launch(tmp_path)
    assert args[args.index("--dir") + 1] == "/plugin root"


@pytest.mark.parametrize("name", ["firebase.json", ".firebaserc"])
def test_firebase_repo_keeps_its_own_directory(tmp_path, name):
    args = launch(tmp_path, name)
    assert "mcp" in args
    assert "--dir" not in args


def test_exposes_what_the_fetcher_calls_and_not_update_environment(tmp_path):
    args = launch(tmp_path)
    tools = args[args.index("--tools") + 1].split(",")
    fetcher = (PLUGIN / "agents" / "firebase-fetcher.md").read_text().split("---")[1]
    needed = [t.split("firebase__")[1].strip() for t in fetcher.replace("\n", ",").split(",") if "firebase__" in t]
    assert needed and set(needed) <= set(tools)
    assert "firebase_update_environment" not in tools
