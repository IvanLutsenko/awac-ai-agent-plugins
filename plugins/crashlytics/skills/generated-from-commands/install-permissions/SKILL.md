---
name: crashlytics-install-permissions
description: Add the exact calls the Crashlytics plugin makes to your settings.json allowlist (fewer permission prompts during /crash-report). Use when the user invokes /install-permissions.
version: 0.1.0
---

> Converted from Claude Code command `/install-permissions`.
> Review and adapt: hooks and MCP tool IDs may need manual mapping for Codex.
> Helper scripts ship in this skill's own `scripts/` directory. Replace
> `<this skill directory>` with the path Codex reported when it loaded this skill —
> a bare relative path would resolve against the repository under review instead.

# Install Crashlytics permissions

Adds the Bash and MCP calls the Crashlytics plugin makes to your settings.json
allowlist so `/crashlytics:crash-report` asks for permission less often.

**What gets added** — rules for the calls the plugin makes that would otherwise ask. They read
the repository and Firebase. What they write: fetched refs, the prerequisites marker, and the
Firebase project and app ids that `fetch-crash-data.py` fills into an existing
`.claude/crashlytics.local.md`.
- git: `git fetch origin --quiet` as it stands, and `git ls-tree`, which has no option that writes
- no rule for `git log`, `git blame`, `git show`: Claude Code runs their read-only forms without asking,
  while a mask such as `git log:*` would also allow `git log --output=<file>`
- firebase CLI: `login:list`, `projects:list --json`, `apps:list --project …`
- crashlytics scripts (validate-report.py, fetch-crash-data.py, check-prerequisites.sh)
- MCP read tools: `crashlytics_get_*`, `crashlytics_list_*`, `crashlytics_batch_get_events`, `crashlytics_get_report`, `firebase_get_*`, `firebase_list_*`

**What is NEVER added** — calls that change your code or git history, Firebase data or the login:
- `git push`, `git commit`, `git reset`, `git rebase`, `git clean`
- `crashlytics_update_issue`, `crashlytics_create_note`, `crashlytics_delete_note`
- `firebase_login`, `firebase_logout`, `firestore_*`, `auth_*`, `storage_*`, `messaging_*`, `realtimedatabase_*`, `remoteconfig_*`

## Step 1: Choose scope

```yaml
AskUserQuestion:
  questions:
    - question: "Where to install the allowlist?"
      header: "Scope"
      options:
        - label: "User-level (~/.claude/settings.json)"
          description: "Applies in every project. Recommended if you use the plugin in multiple repos."
        - label: "Project-level (.claude/settings.local.json)"
          description: "Only this project. Safer if you don't want global allowance."
      multiSelect: false
```

If User-level → SETTINGS_PATH = `~/.claude/settings.json`.
If Project-level → SETTINGS_PATH = `.claude/settings.local.json` (mkdir -p `.claude` if missing).

## Step 2: Read current settings

```yaml
Bash: test -f {SETTINGS_PATH} && echo EXISTS || echo NEW
Read tool: {SETTINGS_PATH}   # if EXISTS

If NEW:
  CURRENT = { "permissions": { "allow": [] } }
Else:
  CURRENT = <parsed JSON>
  Ensure permissions.allow exists, default to []
```

## Step 3: Compute the diff

```python
SAFE_SET = [
    # git: no mask on a subcommand whose options can write, run a program or delete a branch
    "Bash(git fetch origin --quiet)",
    "Bash(git ls-tree:*)",

    # firebase CLI: listing only
    "Bash(firebase login:list)",
    "Bash(firebase projects:list --json)",
    "Bash(firebase apps:list --project *)",

    # crashlytics scripts
    "Bash(<this skill directory>/scripts/check-prerequisites.sh:*)",
    "Bash(python3 <this skill directory>/scripts/validate-report.py:*)",
    "Bash(python3 <this skill directory>/scripts/fetch-crash-data.py:*)",

    # marker: prerequisites checked
    "Bash(touch .claude/crashlytics-prereqs-ok)",

    # MCP — read-only Crashlytics
    "mcp__plugin_crashlytics_firebase__crashlytics_get_issue",
    "mcp__plugin_crashlytics_firebase__crashlytics_batch_get_events",
    "mcp__plugin_crashlytics_firebase__crashlytics_list_events",
    "mcp__plugin_crashlytics_firebase__crashlytics_get_report",
    "mcp__plugin_crashlytics_firebase__crashlytics_list_notes",

    # MCP — read-only Firebase project info
    "mcp__plugin_crashlytics_firebase__firebase_get_environment",
    "mcp__plugin_crashlytics_firebase__firebase_list_apps",
    "mcp__plugin_crashlytics_firebase__firebase_get_project",
    "mcp__plugin_crashlytics_firebase__firebase_list_projects",
    "mcp__plugin_crashlytics_firebase__firebase_get_sdk_config",
]

EXISTING = set(CURRENT["permissions"]["allow"])
TO_ADD   = [r for r in SAFE_SET if r not in EXISTING]

# Versions before 4.5.0 added these; they allow more than reading.
OLD_MASKS = [f"Bash(git {c}:*)" for c in ("status", "log", "blame", "diff", "show", "fetch", "ls-files",
                                          "rev-parse", "merge-base", "branch", "remote", "config --get")]
LEFT_OVER = [r for r in OLD_MASKS if r in EXISTING]
```

If `LEFT_OVER` is not empty, print it, whatever `TO_ADD` holds:

```
{SETTINGS_PATH} still has rules from an older version of this plugin, or your own:
  Bash(git log:*)
  ...
They also allow commands that write: git log --output=<file>, git branch -D,
git fetch --upload-pack=<command>. The plugin no longer needs them. Remove by hand
those you did not add yourself.
```

Do not remove them yourself: a rule the user added looks the same.

If `TO_ADD` is empty → inform user "All Crashlytics permissions already present in {SETTINGS_PATH}." and exit.

## Step 4: Show diff and confirm

Print:

```
Adding {N} new rule(s) to {SETTINGS_PATH}:
  + Bash(git fetch origin --quiet)
  + Bash(git ls-tree:*)
  + ...
```

Then:

```yaml
AskUserQuestion:
  questions:
    - question: "Apply these changes to {SETTINGS_PATH}?"
      header: "Confirm"
      options:
        - label: "Yes, write the file"
          description: "Append the new rules to permissions.allow"
        - label: "Cancel"
          description: "Don't change anything"
      multiSelect: false
```

If Cancel → exit without writes.

## Step 5: Write merged settings

```yaml
NEW = CURRENT
NEW["permissions"]["allow"] = sorted(set(EXISTING) | set(SAFE_SET))

Write tool: {SETTINGS_PATH}
  contents: json.dumps(NEW, indent=2, ensure_ascii=False) + "\n"
```

For project-level path — `mkdir -p .claude` first if needed.

## Step 6: Confirm

Display:

```
Crashlytics allowlist installed.

  Scope: {scope}
  File:  {SETTINGS_PATH}
  Added: {N} rule(s)

Restart your current Claude Code session for permissions to take effect.
Run /crashlytics:crash-report again — the calls listed above no longer ask (writes into .claude/ still may).
```

## Notes

- The script never adds auth or destructive rules.
- Claude Code may still ask before the first write into `.claude/` (config, marker), whatever the rules say.
- The script never modifies `permissions.deny` or other settings sections.
- Existing rules are preserved (set-union merge, sorted output).
- Re-run anytime — duplicate rules are deduplicated.

## Long-term TODO

When Claude Code adds a `permissions` field to `plugin.json` for declarative
allowlists, this command becomes obsolete. Track Anthropic's plugin spec.

## Codex differences

- A non-interactive run (`codex exec`, CI) has nobody to answer a prompt: continue on defaults, honour whatever the invoking prompt already specified, and report which defaults were used. If the whole point of the command is to ask, say that it needs an interactive session and stop rather than inventing answers.
