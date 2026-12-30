#!/usr/bin/env python3
"""Bump plugin version and update all references across the repo.

Usage:
    python3 scripts/publish-plugin.py <plugin_name> [patch|minor|major]

Does:
  1. Bumps version in plugins/{name}/.claude-plugin/plugin.json
  2. Updates the version line in plugins/{name}/README.md
  3. Updates the **Version:** line in the plugin's section of root README.md
  4. Updates its "**name** (vX.Y.Z)" line in CLAUDE.md (Active Plugins)
  5. Updates version in root .claude-plugin/marketplace.json
  6. Updates plugins/{name}/.codex-plugin/plugin.json when present

Every file is read and edited in memory first, so a broken one stops the run before any write.

Does NOT:
  - Write changelog entries (the caller should do this — needs context)
  - Commit or push (the caller decides when)

Output: YAML summary of what was updated + new version string.
Exit code: 0 on success, 1 on error.
"""
import json
import os
import re
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SEMVER = r'\d+\.\d+\.\d+'
README_VERSION = re.compile(
    r'^(.*\*\*Version:\*\* *|Version: *|## Version\s+)' + SEMVER, re.MULTILINE
)


def bump_version(version, bump_type):
    parts = version.split('.')
    if len(parts) != 3:
        raise ValueError(f"Invalid semver: {version}")
    major, minor, patch = int(parts[0]), int(parts[1]), int(parts[2])
    if bump_type == 'major':
        major += 1
        minor = 0
        patch = 0
    elif bump_type == 'minor':
        minor += 1
        patch = 0
    else:  # patch
        patch += 1
    return f"{major}.{minor}.{patch}"


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def dump_json(data):
    return json.dumps(data, indent=2, ensure_ascii=False) + '\n'


def set_version(text, pattern, new_version):
    """Put new_version after group 1 of the first match. None when there is no match."""
    new_text, count = pattern.subn(lambda m: m.group(1) + new_version, text, count=1)
    return new_text if count else None


def set_section_version(text, plugin_name, new_version):
    """The **Version:** line under the plugin's own heading: '### Talk Deck' is talk-deck."""
    def norm(s):
        return re.sub(r'[^a-z0-9]', '', s.lower())

    lines = text.splitlines(keepends=True)
    section = None
    for i, line in enumerate(lines):
        heading = re.match(r'#{2,4}\s+(.+)', line)
        if heading:
            section = norm(heading.group(1))
        elif section == norm(plugin_name):
            new_line = set_version(
                line, re.compile(r'(\*\*Version:\*\*\s*)' + SEMVER), new_version
            )
            if new_line is not None:
                lines[i] = new_line
                return ''.join(lines)
    return None


def set_json_version(text, new_version):
    """Set the version in a plugin manifest, package.json or package-lock.json."""
    data = json.loads(text)
    data['version'] = new_version
    root_pkg = data.get('packages', {}).get('')  # package-lock v2/v3
    if root_pkg is not None:
        root_pkg['version'] = new_version
    return dump_json(data)


def set_marketplace_version(text, plugin_name, new_version):
    data = json.loads(text)
    for entry in data.get('plugins', []):
        if entry.get('name') == plugin_name:
            entry['version'] = new_version
    return dump_json(data)


def main():
    if len(sys.argv) < 2:
        print("Usage: publish-plugin.py <plugin_name> [patch|minor|major]", file=sys.stderr)
        sys.exit(1)

    plugin_name = sys.argv[1]
    bump_type = sys.argv[2] if len(sys.argv) > 2 else 'patch'

    if bump_type not in ('patch', 'minor', 'major'):
        print(f"ERROR: bump type must be patch|minor|major, got '{bump_type}'", file=sys.stderr)
        sys.exit(1)

    plugin_dir = os.path.join(REPO_ROOT, 'plugins', plugin_name)
    if not os.path.isdir(plugin_dir):
        print(f"ERROR: plugin '{plugin_name}' not found at {plugin_dir}", file=sys.stderr)
        sys.exit(1)

    plugin_json = os.path.join(plugin_dir, '.claude-plugin', 'plugin.json')
    if not os.path.isfile(plugin_json):
        print(f"ERROR: no plugin.json at {plugin_json}", file=sys.stderr)
        sys.exit(1)

    old_version = json.loads(read(plugin_json))['version']
    new_version = bump_version(old_version, bump_type)

    plugin_rel = f"plugins/{plugin_name}"
    claude_md_line = re.compile(r'(\*\*' + re.escape(plugin_name) + r'\*\* *\(v)' + SEMVER)

    def bump_json(text):
        return set_json_version(text, new_version)

    edits = {
        f"{plugin_rel}/README.md": lambda t: set_version(t, README_VERSION, new_version),
        "README.md": lambda t: set_section_version(t, plugin_name, new_version),
        "CLAUDE.md": lambda t: set_version(t, claude_md_line, new_version),
        ".claude-plugin/marketplace.json": lambda t: set_marketplace_version(t, plugin_name, new_version),
        f"{plugin_rel}/.codex-plugin/plugin.json": bump_json,
        f"{plugin_rel}/mcp/package.json": bump_json,
        f"{plugin_rel}/mcp/package-lock.json": bump_json,
        # Last: until it is written, a rerun starts from the same old version.
        f"{plugin_rel}/.claude-plugin/plugin.json": bump_json,
    }
    new_texts = {}
    no_version_line = []
    for rel, edit in edits.items():
        path = os.path.join(REPO_ROOT, rel)
        if not os.path.isfile(path):
            continue
        text = read(path)
        new_text = edit(text)
        if new_text is None:
            no_version_line.append(rel)
        elif new_text != text:
            new_texts[rel] = new_text

    for rel, text in new_texts.items():
        with open(os.path.join(REPO_ROOT, rel), 'w', encoding='utf-8') as f:
            f.write(text)

    # Output summary
    print("publish:")
    print(f"  plugin: {plugin_name}")
    print(f"  old_version: {old_version}")
    print(f"  new_version: {new_version}")
    print(f"  bump: {bump_type}")
    print(f"  updated_files:")
    for rel in new_texts:
        print(f"    - {rel}")
    if no_version_line:
        print("  no_version_line:")
        for rel in no_version_line:
            print(f"    - {rel}")
    print(f"  remaining:")
    print(f"    - Add changelog entry to plugins/{plugin_name}/README.md")
    print(f"    - Add 'What\\'s New' to root README.md")
    print(f"    - Commit and push")


if __name__ == '__main__':
    main()
