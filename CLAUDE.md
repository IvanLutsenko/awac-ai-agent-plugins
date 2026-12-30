# CLAUDE.md — Plugin Marketplace

## Active Plugins

- **crashlytics** (v4.4.8) — Multi-platform crash analysis with git blame forensics
- **obsidian-tracker** (v4.5.11) — Project tracking, task management, session logging via Obsidian
- **locale-notifications** (v2.0.1) — macOS notifications in system language
- **combined-review** (v1.30.0) — Multi-agent code review + CodeRabbit CLI; GitHub PR + GitLab MR with inline resolvable threads on both; `/rereview` verifies threads + reviews new code + resolves + approves on both; `/review-sweep` and `/author-sweep` go over every open PR/MR you review or authored; all five agents on every review, no per-agent switches; opt-in Agent 8 checks the diff against the Jira ticket and its parents (`/review-config tracker`); `/review-stats` counts posted threads, resolved share and 👍/👎 by source agent; `/review-config` for language/model/CodeRabbit/second vendor/voice/feedback/localization/accessibility/rules
- **clip-maker** (v1.3.2) — Automated vertical clip creator (whisper + Claude + ffmpeg)
- **drawbridge** (v0.1.2) — Bridge briefs to image-gen web UIs (Gemini/ChatGPT/Grok/Midjourney), per-target prompt tuning
- **plugin-cross-port** (v0.13.3) — Bidirectional CC ↔ Codex plugin conversion (agents → standalone Codex skills)
- **auto-theme** (v1.1.3) — Syncs Claude Code + Codex themes with macOS light/dark; bundles gruvbox-light / sunset-drive
- **nyan-progress** (v0.1.1) — Nyan Cat + full-width rainbow over the turn spinner (mod: function hooks); `/nyan gif|pixel|dots`
- **push-gate** (v0.3.0) — Confirms every git push in a native dialog (mod: function hooks); marks the confirmed call for a PreToolUse guard that denies every other push
- **talk-deck** (v0.6.1) — Talk decks on top of the Craft skill: holiday theme per talk, themed Harold, `/deck-new`, `/deck-harold`, `/deck-pdf` (`--into` a repo with a share link), `/deck-google-slides`, `/deck-review`, `/deck-rehearse`, `/deck-publish`, static check hook

## Plugin Structure

```
plugins/{name}/
├── .claude-plugin/plugin.json   # Manifest
├── .mcp.json                    # Optional MCP servers
├── commands/*.md                # Slash commands
├── agents/*.md                  # Agents
└── standards/*.md               # Knowledge base
```

## Command Format

```markdown
---
description: Shown in /help
argument-hint: "path/to/file"
allowed-tools: ["Read", "Write", "Bash"]
---
Instructions for Claude...
```

## Agent Format

```markdown
---
name: agent-name
description: Role description
tools: Read, Write, Bash
model: sonnet
---
System prompt...
```

## Development

```bash
# Create plugin
mkdir -p plugins/{name}/{.claude-plugin,commands,agents}

# Test locally
/plugin install ./plugins/{name}

# Publish
git add . && git commit -m "feat(name): desc" && git push
```

## Cross-Port Managed Plugins

Plugins attached through `plugin-cross-port` reconcile marketplace entries
automatically:

```bash
python3 plugins/plugin-cross-port/scripts/cross_port.py marketplace sync
python3 plugins/plugin-cross-port/scripts/cross_port.py marketplace check
```

For semantic gaps, use:

```bash
python3 plugins/plugin-cross-port/scripts/cross_port.py plugin adapt plugins/example
python3 plugins/plugin-cross-port/scripts/cross_port.py plugin adapt plugins/example --apply
```

For attached plugins, `.plugin-cross-port.marketplace.json` owns marketplace
state and each plugin `.plugin-cross-port.json` owns plugin source-of-truth.
Keep manual marketplace updates only for plugins that are not attached to
cross-port.

## Conventions

- Russian UI text for bereke/crashlytics (market-specific)
- English for technical code
- Agents load standards from `standards/*.md`

## Release Checklist

**ОБЯЗАТЕЛЬНО при каждом изменении плагина — НЕ ЗАБЫВАЙ:**

1. **Version bump** — обнови `version` в `.claude-plugin/plugin.json` (semver: patch для фиксов, minor для фич, major для breaking changes)
2. **marketplace.json** — обнови версию и описание в `.claude-plugin/marketplace.json`
3. **Plugin README** — обнови `plugins/{name}/README.md`: версию, changelog, новые команды/фичи
4. **Root README** — обнови `README.md` в корне: версию, "What's New", Quick Start если изменились команды
5. **CLAUDE.md** — обнови версию плагина в секции Active Plugins (этот файл)
6. **Commit + Push** — всё это в одном коммите, затем `git push`

Всё это делается в том же коммите что и изменения, не отдельно.
**НЕ СЧИТАЙ ЗАДАЧУ ЗАВЕРШЁННОЙ ПОКА НЕ ВЫПОЛНЕНЫ ВСЕ 6 ПУНКТОВ.**
