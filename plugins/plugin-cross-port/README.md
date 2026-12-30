# plugin-cross-port

Bridge between Claude Code and Codex plugin formats.

Converts individual plugins in either direction and reconciles dual-target
Claude Code and Codex marketplaces. A repository chooses one canonical
marketplace, while each plugin keeps its own `source_of_truth`.

**Version:** 0.14.0

---

## Installation

**Claude Code:**
```bash
/plugin marketplace add https://github.com/IvanLutsenko/awac-ai-agent-plugins
/plugin install plugin-cross-port
```

**Codex CLI:**
```bash
codex plugin marketplace add IvanLutsenko/awac-ai-agent-plugins
codex plugin add plugin-cross-port@awac-ai-agent-plugins
```

---

## One-shot conversion

### Via skill (interactive)

When working in Claude Code:

```
Convert plugins/obsidian-tracker to Codex
```

The `cc-to-codex` skill will analyze the plugin and generate Codex-compatible files.

### Via script (deterministic)

```bash
# Preview changes (nothing written)
python3 plugins/plugin-cross-port/scripts/convert_cc_to_codex.py plugins/obsidian-tracker --repo-root . --dry-run

# Run conversion
python3 plugins/plugin-cross-port/scripts/convert_cc_to_codex.py plugins/obsidian-tracker --repo-root .

# Force overwrite all generated files
python3 plugins/plugin-cross-port/scripts/convert_cc_to_codex.py plugins/obsidian-tracker --repo-root . --force

# Strict: fail if hooks are unresolved (agents are auto-converted)
python3 plugins/plugin-cross-port/scripts/convert_cc_to_codex.py plugins/obsidian-tracker --repo-root . --strict

# CLI wrapper without marketplace side effects
python3 plugins/plugin-cross-port/scripts/cross_port.py \
  plugin convert plugins/obsidian-tracker --from claude-code --to codex
```

### Output

For a plugin at `plugins/obsidian-tracker` the script generates:

```
plugins/obsidian-tracker/
  .codex-plugin/
    plugin.json                          <- Codex manifest (no hooks, skills-only)
  skills/
    generated-from-commands/
      projects/SKILL.md                  <- converted from commands/projects.md
      project-new/SKILL.md
      ... (one per command)
    generated-from-agents/
      <agent-name>/SKILL.md              <- converted from agents/<agent-name>.md
      ... (one per agent)
  .plugin-cross-port.json                <- decision file (JSON)

.agents/plugins/marketplace.json         <- Codex marketplace entry added in standalone script mode
```

---

## Codex → Claude Code

### Via skill (interactive)

```
Convert plugins/my-codex-plugin from Codex to Claude Code
```

### Via script (deterministic)

```bash
# Preview changes
python3 plugins/plugin-cross-port/scripts/convert_codex_to_cc.py plugins/my-codex-plugin --repo-root . --dry-run

# Run conversion
python3 plugins/plugin-cross-port/scripts/convert_codex_to_cc.py plugins/my-codex-plugin --repo-root .

# CLI wrapper without marketplace side effects
python3 plugins/plugin-cross-port/scripts/cross_port.py \
  plugin convert plugins/my-codex-plugin --from codex --to claude-code
```

### Output

```
plugins/my-codex-plugin/
  .claude-plugin/
    plugin.json                          <- CC manifest
  commands/
    generated-from-codex-<skill>.md      <- one per Codex skill
  .plugin-cross-port.json                <- source_of_truth: codex
```

---

## Marketplace reconciliation

Attach a repository marketplace once, then use deterministic full-list sync:

```bash
python3 plugins/plugin-cross-port/scripts/cross_port.py \
  marketplace attach --source claude-code

python3 plugins/plugin-cross-port/scripts/cross_port.py marketplace sync
python3 plugins/plugin-cross-port/scripts/cross_port.py marketplace check

python3 plugins/plugin-cross-port/scripts/cross_port.py \
  plugin attach plugins/example --source codex

python3 plugins/plugin-cross-port/scripts/cross_port.py \
  plugin switch-source plugins/example --to claude-code
```

`marketplace attach` records repository-level state in
`.plugin-cross-port.marketplace.json`. The selected marketplace owns root
metadata and active plugin ordering. Each plugin state file owns its own
`source_of_truth`, so mixed repositories are supported.

Sync never deletes a plugin. If a canonical marketplace entry is gone but
`plugins/<name>/` is still there, `marketplace sync` fails and changes nothing:
restore the entry, or delete the directory yourself and run it again.

When a plugin fails to convert, sync exits 1, puts that plugin's files back and
writes neither marketplace nor the marketplace state, so the published state stays
the last good one. Plugins that did convert keep their regenerated files on disk,
unstaged. Review-required Codex targets are published with
`policy.installation: "NOT_AVAILABLE"`; review-required Claude Code targets are
omitted, because there is no confirmed disabled field.

`marketplace check` changes nothing and exits 1 when generated output is stale or
a version in the Claude Code marketplace differs from the plugin's `plugin.json`.

The pre-commit hook delegates to `marketplace sync --changed-only ... --stage`
and rejects staged edits on generated sides according to plugin-level state.
`--stage` adds only what sync writes: the generated side and state file of the
synced plugins, the generated marketplace and the marketplace state. Output is
generated from the working tree, so a plugin with unstaged sources (manifest,
`commands/`, `agents/`, `scripts/`) keeps its output out of the commit, and a
commit that takes only part of a plugin's source changes is rejected: stage or
stash the rest.

See `references/continuous-mode.md` for GitHub Actions and pre-commit hook examples.

---

## Semantic adaptation

`0.7.0` adds an explicit review workflow for behavior that cannot be
mechanically derived:

```bash
python3 plugins/plugin-cross-port/scripts/cross_port.py plugin adapt plugins/example
python3 plugins/plugin-cross-port/scripts/cross_port.py plugin adapt plugins/example --apply
```

`plugin adapt` writes:

- `plugins/example/.plugin-cross-port/adaptation-plan.md`
- `plugins/example/.plugin-cross-port/adaptation-state.json`

The analyze command does not modify target files. `--apply` applies the whole
reviewed plan atomically and rejects stale source snapshots. During
`marketplace sync`, reproducible adaptation rules are replayed. Stale critical
semantic adaptations set plugin status to `needs-review`; Codex marketplace
entries become `NOT_AVAILABLE`. Stale non-critical adaptations keep the target
available and emit a warning.

---

## Limitations

- **Hooks** — `SessionStart`, `PostToolUse`, etc. have no Codex equivalent. Implement as GitHub Actions if needed.
- **Agents** — **auto-converted** to standalone Codex skills under `skills/generated-from-agents/<name>/SKILL.md` (Codex has no separate agents concept). Orchestration a command did via the Task tool is *not* rewritten — the generated command-skill still references the agents by name, and they now exist as skills. Inlining full multi-agent orchestration remains per-plugin manual work.
- **`${CLAUDE_PLUGIN_ROOT}`** — CC-specific path variable. `${CLAUDE_PLUGIN_ROOT}/scripts/...` → the skill's **own** `scripts/`, copied in beside `SKILL.md` and referenced as `<this skill directory>/scripts/...`; a marketplace-relative path resolves only when Codex runs inside the marketplace. Any other use is rewritten to the plugin's repo-relative path (`plugins/<name>`).
- **`allowed-tools`** — CC per-command tool allowlist has no Codex analog; **auto-dropped** from generated skill frontmatter.
- **MCP tool names** — same `.mcp.json` format, but verify tool IDs work in target environment.
- **Semantic adaptation** — hooks and ecosystem-specific paths still require
  review through `plugin adapt`; sync never invents new semantic behavior.

---

## Reference

- `references/mapping.md` — CC -> Codex field mapping table
- `references/decision-file.md` — `.plugin-cross-port.json` schema
- `references/continuous-mode.md` — CI and pre-commit examples

---

## Changelog

### 0.14.0
- **Fixed:** the pre-commit hook staged the whole working tree (`git add -A`), so a commit of one plugin also took unfinished edits of other plugins and untracked files. `marketplace sync --stage` now adds only what sync writes. Files listed in `manually_maintained` are left to you.
- **Changed:** a commit that takes only part of a plugin's source changes (manifest, `commands/`, `agents/`, `scripts/`), or only part of the canonical marketplace, is rejected with the list of files to stage or stash. Output is generated from the working tree and would not match the commit. When none of the plugin's source changes are staged, its output just stays out of the commit.
- **Breaking:** sync no longer deletes `plugins/<name>/` when its marketplace entry is gone. A renamed entry used to erase the directory together with files git does not track. Sync now fails and changes nothing; restore the entry, or delete the directory yourself.
- **Breaking:** when a plugin fails to convert, sync writes neither marketplace nor the marketplace state. The failure used to be saved, so the next unrelated commit published that plugin as `NOT_AVAILABLE` and its `manually_maintained` list was lost. `marketplace attach` follows the same rule and no longer clears `manually_maintained` of a plugin that is already attached. Review-required plugins are still published as `NOT_AVAILABLE`.
- **Fixed:** a failed sync no longer turns symlinks inside the plugin into regular files, and a dangling symlink no longer breaks the hook. If putting the files back fails, the snapshot is kept and its path is printed.
- **Fixed:** plugin snapshots are removed from the temp directory after every sync. Earlier versions left one copy per plugin per run; delete old `plugin-cross-port-snapshot-*` directories by hand.
- **Changed:** repository copies made by `check` and the hook skip `node_modules`.
- **Added:** `marketplace check` fails when a version in the Claude Code marketplace differs from the plugin's `plugin.json`, Claude Code-only plugins included.

### 0.13.3
- **Fixed:** `/install-hook` called with more than one word (free text around the path, or a path with a space) wrote a broken hook: Claude Code replaced `$1` in the hook text with the second word, so every plugin sync ran on that word instead of the plugin. The hook now uses `$*`, which Claude Code leaves alone. If you installed the hook that way, run `/install-hook` again.

### 0.13.2
- **Fixed:** `.plugin-cross-port.json` no longer carries `generated_at`. Nothing read it (`marketplace check` already ignored it), but every sync changed it, so the pre-commit hook staged the state file of every plugin, including plugins the commit never touched. A rerun now leaves its content byte-for-byte unchanged. The next sync drops the key from existing state files once; `check` keeps ignoring it in files written by older versions.

### 0.13.1
- **Merged:** 0.12.3 and 0.12.4 were released on `next` after 0.13.0 on `main`; 0.13.1 carries both.

### 0.13.0
- **Added:** `capabilities` in the Codex manifest comes from `"capabilities"` in the plugin's own `.claude-plugin/plugin.json` (for example `["Read"]` for a read-only plugin), so `marketplace sync` keeps it; an invalid value fails the conversion. Same contract as the corporate copy already uses for kozai. It used to be `["Read", "Write"]` for every plugin, read-only ones included, and a hand edit of the manifest was overwritten on the next sync. Without the key the value stays `["Read", "Write"]`. Codex only shows this list in its plugin UI and enforces nothing; `references/mapping.md` no longer calls it a replacement for `allowed-tools`.

### 0.12.4
- **Fixed:** A run on Windows writes what a run on macOS or Linux writes. The pre-commit hook regenerated every
  Codex file with CRLF line ends and `\` in paths (`./plugins\crashlytics` in the Codex marketplace,
  `plugins\<name>` inside generated skills), so a commit from Windows rewrote the whole Codex side; and
  a `✅` in the report crashed the conversion on a console with a legacy code page. Files are now
  written with `\n` line ends, relative paths are always `/`-separated, and the report is printed as
  UTF-8. Pinned by `tests/test_platform_neutral_output.py`. A checkout with `core.autocrlf=true` still
  turns generated files into CRLF and `marketplace check` reports them stale; pin them with `eol=lf` in
  `.gitattributes`, as this repository does.

### 0.12.3
- **Fixed:** the generated Codex manifest declares `"commands": []`. Codex turns every `commands/*.md` it can parse into a `source-command-*` skill of its own at install time — the ones without `$ARGUMENTS` or `${CLAUDE_PLUGIN_ROOT}` — so a plugin whose commands were converted to skills offered each of those twice (obsidian-tracker: 17 duplicates). An explicit empty list switches the migration off; checked on codex 0.166 by installing with and without it. Found by `scripts/codex-smoke.py`.

### 0.12.2
- **Fixed:** `skills_authored` now covers agents too. A plugin whose Codex skills are hand-written got its agents generated as Codex skills anyway (only command skills were skipped), so they sat beside the authored ones and duplicated them. Both are skipped now, and the generated folders are removed.

### 0.12.1
- **Changed:** Its own Codex skill (`install-hook`) is rebuilt by the rules of 0.11–0.12: helper scripts bundled into the skill, plus the `## Codex differences` note. The converter itself is unchanged.

### 0.12.0
- **Converted command skills end with a `## Codex differences` section** naming the CC assumptions the Codex runtime cannot honour, and only those that apply to that command: no per-sub-agent model, concurrency slots that count the main agent (so "in parallel" can mean in batches), and prompts with nobody to answer them in `codex exec`/CI. A live Codex run reported all three itself, after silently working around them — a converted skill should say them up front instead.

### 0.11.0
- **Helper scripts now ship inside the generated Codex skill.** `${CLAUDE_PLUGIN_ROOT}/scripts/...` used to be rewritten to a path relative to this marketplace, which resolves only when Codex happens to run inside it — never, for a tool that acts on another repository. Codex proved it live: `python3 plugins/combined-review/scripts/filter-findings.py` → `No such file or directory`. The converter now copies `scripts/` next to the generated `SKILL.md`, rewrites references to `<this skill directory>/scripts/...`, and adds a header line telling the model to substitute the skill path Codex reported. Copies are overwritten on every run — a stale helper runs and looks right, which is worse than a missing one.
- `${CLAUDE_PLUGIN_ROOT}` pointing anywhere other than `scripts/` keeps the previous repo-relative rewrite.

### 0.10.1
- Fix skill frontmatter `name:` values for hand-authored skills so they match directory kebab-case identifiers (`cc-to-codex`, `codex-to-cc`, `maintain-dual-target`)

### 0.10.0
- **Breaking:** state files renamed to match their JSON content: `.plugin-cross-port.yaml` → `.plugin-cross-port.json`, `.plugin-cross-port.marketplace.yaml` → `.plugin-cross-port.marketplace.json`, `.plugin-cross-port/adaptation-state.yaml` → `adaptation-state.json`. When upgrading, rename existing state files (`git mv`) and update the installed pre-commit hook (`/plugin-cross-port:install-hook`). `.plugin-cross-port.config.yaml` is real YAML and keeps its name.

### 0.9.0
- Auto-convert `agents/*.md` → `skills/generated-from-agents/<name>/SKILL.md` (CC → Codex). The `<example>` trigger blocks CC packs into agent descriptions are stripped; `${CLAUDE_PLUGIN_ROOT}` is rewritten. `decisions.agents_converted` now reflects reality; `--strict` only gates on hooks.
- Fix decision-file round-trip: `.plugin-cross-port.json` is written as JSON (via `plugin_state`) so it loads back on re-runs. It was previously written as nested YAML that the JSON-first loader rejected, crashing every second conversion.

### 0.8.0
- Add `skills_authored` marketplace-state flag: plugins with hand-authored Codex skills skip mechanical `commands/` → `skills/generated-from-commands/` generation (manifest + marketplace entry are still synced); existing mechanical output is removed
- Flag is preserved across `marketplace attach`

### 0.7.0
- Add `plugin adapt` and `plugin adapt --apply`
- Write adaptation plan and adaptation state under `.plugin-cross-port/`
- Reject stale source snapshots before applying reviewed plans
- Replay reproducible adaptation rules during sync
- Mark stale critical semantic adaptations as needs-review

### 0.6.0
- Add marketplace attach, sync and check workflows
- Support mixed Claude Code-first and Codex-first plugins
- Reconcile ordered marketplace entries and preserve non-derived policy fields
- Mark unavailable Codex targets with NOT_AVAILABLE and omit broken CC targets
- Remove plugin directories when canonical marketplace entries are removed
- Replace hook direction guessing with declared source-of-truth enforcement

### 0.5.0
- Remove stale converter-owned commands and skills when source files disappear
- Honor plugin-relative `manually_maintained` paths in both conversion directions
- Preserve manually maintained generated files during cleanup

### 0.4.0
- Repo-level config `.plugin-cross-port.config.yaml`: `plugins_dir`, `codex_marketplace`, `default_source_of_truth`
- Config read by both Python scripts and pre-commit hook

### 0.3.0
- `/cross-port:install-hook` — install pre-commit hook into any git repo with absolute scripts path

### 0.2.0
- Added Codex → CC direction: `convert_codex_to_cc.py` script + `codex-to-cc` skill
- Capabilities → allowed-tools mapping (Read/Write/Execute/Network)
- Round-trip recovery: strips "Converted from Claude Code command" headers on reverse pass
- `source_of_truth` field in `.plugin-cross-port.json`

### 0.1.0
- Initial release: one-shot conversion script, cc-to-codex skill, maintain-dual-target skill
- Supports: commands -> skills, manifest conversion, Codex marketplace entry
- Limitations: agents and hooks require manual handling
