# Obsidian Tracker

Project tracking, task management with kanban boards, bug logging, decision records (ADR), session management, and engineering traceability via Obsidian. **Auto-tracks sessions, actions, bugs, and commits via hooks.**

## Installation

**Claude Code:**
```bash
/plugin marketplace add https://github.com/IvanLutsenko/awac-ai-agent-plugins
/plugin install obsidian-tracker   # MCP server auto-builds on first run
```

**Codex CLI:**
```bash
codex plugin marketplace add IvanLutsenko/awac-ai-agent-plugins
codex plugin add obsidian-tracker@awac-ai-agent-plugins
```

> The Obsidian features run through an MCP server (`plugins/obsidian-tracker/mcp`).
> Auto-tracking hooks are Claude Code-specific and do not run under Codex.

## Features

- **Project Management**: List, create, archive, restore, and delete projects
- **Subproject Tree**: Hierarchical project view with `X.Y` numbering for nested subprojects
- **Task Management**: Kanban board with Backlog/In Progress/Review/Done columns
- **Bug Lifecycle**: Create, track, and close bug reports with priority levels
- **Decision Records (ADR)**: Lightweight Architecture Decision Records with lifecycle (Active → Closed/Superseded)
- **Entity Linking**: Link commits, PRs, tasks, bugs, and decisions to each other for traceability
- **Session Logging**: Record Claude Code sessions with structured summaries
- **Auto-Tracking**: Automatic session, file edit, and commit tracking via hooks
- **Orphan Recovery**: Detects stale tracking files from crashed/closed sessions and auto-saves them
- **Resume Context**: `/where-was-i` aggregates last session, active tasks, open bugs, and decisions
- **Project Lifecycle**: Active → Archived → Deleted
- **Search**: Find projects by tags or content

## Commands

| Command | Description |
|---------|-------------|
| `/projects` | List all projects |
| `/projects [name]` | Show project details |
| `/project-new` | Create new project |
| `/project-bug [project]` | Create bug report |
| `/bug-close [project]` | Close a bug report |
| `/project-archive [action] [project]` | Archive, restore, or delete a project |
| `/task [project] [title]` | Create a task on the kanban board |
| `/done [project] [task-id]` | Mark task as done |
| `/today [project]` | Show today's tasks and progress |
| `/pulse [project]` | Project health and activity overview |
| `/import [project]` | Import data into a project |
| `/session-log [project]` | Manual session log |
| `/track-start [project]` | Start auto-tracking |
| `/track-stop` | Stop tracking + save to Obsidian |
| `/track-status` | Show current tracking status |
| `/where-was-i` | Resume context: last session, active tasks, open bugs, decisions |
| `/decision-new` | Create a lightweight ADR |
| `/decision-close [id]` | Close an active decision |
| `/decision-supersede [id]` | Supersede a decision with a new one |
| `/decision-link [id]` | Link commits, PRs, tasks, or bugs to a decision |

## Auto-Tracking

### How it works

```
/track-start my-project
    ↓
Work normally — edit files, commit, use TodoWrite
    ↓
Actions, file edits, and commits automatically recorded
    ↓
/clear or /track-stop
    ↓
Session + structured summary saved to Obsidian
```

### Hooks

| Hook | Trigger | Type | Action |
|------|---------|------|--------|
| PreCompact | Before context compression | command | Feeds tracking state to the compaction summarizer so it survives compaction |
| PermissionRequest | obsidian-tracker MCP tool call | command | Auto-allows read-only and additive tools; `deleteProject`/`deleteTask`/`archiveProject`/`restoreProject`/`initVault` are left to your permission settings |
| SessionStart:clear | `/clear` | command | Saves raw session to vault, then asks Claude via `additionalContext` to enrich it with a semantic summary |
| SessionStart:compact\|resume | Context compact, resume | command | Remind about active tracking |
| SessionStart:startup | Fresh session | command | Orphan recovery + auto-detect project via `findProjectByLocalPath` |
| PostToolUse:TodoWrite | TodoWrite | prompt | Records completed todos to tracking file |
| PostToolUse:Edit | Edit | command | Records edited filenames to tracking file |
| PostToolUse:Write | Write | command | Records created filenames to tracking file |
| PostToolUse:Bash | Bash (git commit) | command | Captures commit hashes to tracking file |
| Stop | Agent turn ends | command | Silent — mechanical tracking is done by the PostToolUse hooks, semantic review moved to `/track-stop` |

> Command-type hooks are bash scripts in `hooks/` — they never error even if the MCP server is unavailable. Prompt-type hooks depend on Claude executing the instruction, and only run inside the interactive REPL (`Prompt stop hooks are not yet supported outside REPL`) — so anything that must not silently skip is a command hook.

### Orphan recovery

If a session was interrupted (terminal closed, crash), the startup hook detects stale tracking files (>5 min old) and auto-saves them to Obsidian before starting a new session. If the project is not in the vault, its short name fits several projects, or a folder cannot be written, the hook says that nothing was saved and keeps the file.

### Tracking file

Located at `.claude/obsidian-tracking.json`:
```json
{
  "project": "my-project",
  "goal": "Fix bugs",
  "startedAt": "2024-01-29T10:00:00Z",
  "actions": ["✅ Fix search", "✏️ README.md", "💾 commit a1b2c3d"],
  "linkedCommits": ["a1b2c3d"],
  "pid": 12345
}
```

`pid` is the Claude process that started the tracking or went on with it: after `claude --resume`, or as a new session within five minutes. While it runs, `/clear` and new sessions in the same folder leave the file alone. The folder still has one file: work of a second session is added to it.

## MCP Tools

| Tool | Description |
|------|-------------|
| `initVault` | Initialize with vault path |
| `getConfig` | Get current configuration |
| `listProjects` | List all projects with subproject tree (supports `includeArchived`) |
| `getProject` | Get project details |
| `createProject` | Create new project |
| `archiveProject` | Archive a project (move to `_archive/`; the dashboard keeps its place in `archived-from`) |
| `restoreProject` | Restore an archived project |
| `deleteProject` | Permanently delete a project |
| `addTask` | Create task with auto-increment ID + kanban board |
| `updateTask` | Move task between kanban columns |
| `deleteTask` | Delete task from project and board |
| `listTasks` | List tasks with board statuses |
| `updateProject` | Update description, status, or append context to README |
| `addBug` | Add bug report |
| `closeBug` | Close a bug report (full title, or a part that fits one bug only) |
| `addSession` | Add session log |
| `addSessionSummary` | Create structured session summary with linked entities |
| `getResumeContext` | Aggregate last session, active tasks, open bugs, decisions |
| `findProjectByLocalPath` | Find project by local filesystem path |
| `addDecision` | Create lightweight ADR with auto-increment ID |
| `getDecision` | Get decision details by ID |
| `closeDecision` | Close a decision |
| `supersedeDecision` | Supersede a decision with a new one (closes old, creates new) |
| `listDecisions` | List decisions, optionally filtered by status |
| `linkEntity` | Link commits/PRs/decisions/sessions to any entity |
| `search` | Search by tag (e.g., `tag:bug`) |

## Permissions

The plugin auto-allows read-only and additive MCP tools via a `PermissionRequest` hook (`hooks/auto-allow-mcp.sh`) — no manual approval needed for the operations below. Every other tool falls through to the default permission flow.

### Auto-allowed (read-only)

| Tool | Description |
|------|-------------|
| `findProjectByLocalPath` | Find project by local filesystem path |
| `getConfig` | Get current configuration |
| `getDecision` | Get decision details by ID |
| `getProject` | Get project details |
| `getResumeContext` | Aggregate last session, tasks, bugs, decisions |
| `listDecisions` | List decisions, optionally filtered by status |
| `listProjects` | List all projects |
| `listTasks` | List tasks with board statuses |
| `search` | Search by tag |

### Auto-allowed (mutating)

| Tool | Description |
|------|-------------|
| `addBug` | Add bug report |
| `addDecision` | Create lightweight ADR |
| `addSession` | Add session log |
| `addSessionSummary` | Create structured session summary |
| `addTask` | Create task with auto-increment ID + kanban board |
| `closeBug` | Close a bug report |
| `closeDecision` | Close a decision |
| `createProject` | Create new project |
| `linkEntity` | Link commits/PRs/decisions/sessions to entities |
| `supersedeDecision` | Supersede a decision with a new one |
| `updateProject` | Update description, status, or append README context |
| `updateTask` | Move task between kanban columns |

### Not auto-allowed

| Tool | Description |
|------|-------------|
| `deleteProject` | Permanently delete a project |
| `deleteTask` | Delete task from project and board |
| `archiveProject` | Archive a project (moves the whole folder to `_archive/`) |
| `restoreProject` | Restore an archived project |
| `initVault` | Set the vault path — for every running session at once |

The plugin's own slash commands do not pre-approve them either (`allowed-tools` in `commands/*.md`). An `allow` rule in your settings still does, `mcp__plugin_obsidian-tracker_obsidian__*` included.

### Overriding the policy

A `deny` rule in `~/.claude/settings.json` always wins over the hook. An `ask` rule may not: the hook answers permission prompts, and Claude Code documents precedence for `deny` only.

```json
{
  "permissions": {
    "deny": [
      "mcp__plugin_obsidian-tracker_obsidian__createProject"
    ]
  }
}
```

To disable auto-allow entirely, disable the plugin or remove the `PermissionRequest` hook block from your local plugin copy.

## Setup

1. Install plugin:
   ```bash
   /plugin install obsidian-tracker
   ```

2. Build MCP server:
   ```bash
   cd plugins/obsidian-tracker/mcp && npm install && npm run build
   ```

3. On first command use, you'll be prompted for your Obsidian vault path.

## Obsidian Structure

```
{vault}/
├── {project-name}/
│   ├── !Project Dashboard.md    # Main dashboard (frontmatter: status, description, etc.)
│   ├── README.md                 # Project description
│   ├── Board.md                  # Kanban board (Backlog/In Progress/Review/Done)
│   ├── TASK-{id} - {title}.md   # Task files
│   ├── BUG - {title}.md         # Bug reports (Status: Open/Closed)
│   ├── Decisions/
│   │   └── DEC-{id} - {title}.md  # Decision records (ADR)
│   ├── {subproject}/             # Subproject (detected by Dashboard or README.md)
│   │   ├── !Project Dashboard.md
│   │   └── BUG - {title}.md
│   └── Sessions/
│       ├── Session - YYYY-MM-DD.md    # Session logs
│       └── Summary-{id}.md           # Structured session summaries
└── _archive/
    └── {archived-project}/       # Archived projects (same structure)
```

## Version

4.5.14

## Changelog

### 4.5.14
- **Changed:** `/task` no longer pre-approves `deleteTask`. The command never used it, but as long as it ran, a task and its note could be deleted without a permission check.

### 4.5.13
- **Fixed:** hooks that run at the same time in one folder wait for each other. Parallel edits used to lose actions, and several sessions that started together saved one unfinished session several times.
- **Fixed:** a tracking file with broken content is put aside as `.claude/obsidian-tracking.broken.*.json`, and a message names it. It used to stay as "Tracking active" without a name.

### 4.5.12
- **Fixed:** two Claude sessions in one folder. `/clear` or a new session no longer ends the tracking of another session that still runs: the tracking file now records the Claude process that owns it. `claude --resume` takes the file over. `/projects` and `/project-new` no longer replace the record of a running session, and save the one a finished session left.
- **Fixed:** `listProjects` shows projects that have only a README or a board. They used to be missing, archived ones too.
- **Fixed:** the status of a bug is its own status line. A line quoted in the text used to be closed or counted instead. The same for the status of a decision.
- **Fixed:** `closeBug` and `closeDecision` keep the resolution or the reason when the note has no `Next Steps` or `Consequences` section. `closeDecision` refuses a decision that is not active.
- **Fixed:** `initVault` and the config accept a path with `~` or `$HOME`. It used to create a folder named `~`. `initVault` refuses an empty or relative path.
- **Fixed:** several `git commit` calls joined in one command are recorded, not only the first one. Calls inside quotes or after a message of several lines can still be missed. Hooks that run at the same time no longer empty the tracking file. The duration of a session is recorded on Linux too.
- **Changed:** `archiveProject` refuses a project that is a relative symlink: in the archive it would lead nowhere.

### 4.5.11
- **Fixed:** `restoreProject` puts a subproject back under its parent. It used to land at the top of the vault. The dashboard keeps the place in `archived-from`; when it does not, or when the parent is gone, the project goes to the top and the answer says so. A folder renamed in `_archive` comes back under its new name.
- **Fixed:** subprojects of two parents with the same name can both be archived: the second one becomes `name (parent)`.
- **Fixed:** `deleteProject` and `archiveProject` refuse a folder that is not a project (no dashboard, README or board), such as `.obsidian` or `alpha/Sessions`. `createProject` refuses `_archive`, `Sessions` and names that start with a dot, and a parent in the archive.
- **Fixed:** `deleteProject` and `archiveProject` do not reach outside the vault through a symlinked folder, and a short name no longer finds a project in a hidden folder such as `.trash`.
- **Fixed:** a description of several lines is one line in the dashboard properties. Its other lines used to be read as properties.
- **Changed:** the slash commands no longer pre-approve `deleteProject`, `archiveProject`, `restoreProject` and `initVault`: each call goes through the default permission flow, unless your own settings allow it. In `auto` mode that is an automatic check, not always a question to you.

### 4.5.10
- **Fixed:** the session of a subproject tracked by its short name is saved by the hooks. It used to be looked up only at the top of the vault, so it was never saved.
- **Fixed:** the startup hook says "saved to vault" only when it is. Otherwise it says that nothing was saved and where the record is.
- **Fixed:** `updateProject` refuses a status, repository or local path when the project has no dashboard to keep them, and changes nothing. It used to report success. `updateTask` says when the completion date and time spent were not saved.
- **Fixed:** notes and boards with Windows line endings are read and updated. Properties used to stay unchanged, `linkEntity` added a second block of them, and a board got a second set of columns.
- **Fixed:** the hook that saves a session does not write outside the vault when the tracked name is `..` or alike.
- **Fixed:** a bug or decision with ".md" in its title is shown under its full title, so `closeBug` finds it by the title you see.

### 4.5.9
- **Fixed:** `addBug` refuses a title that is already taken. It used to overwrite the old report with its attempted fixes, resolution and status, and report success.
- **Fixed:** `closeBug` closes the bug you named: the exact title wins, and a part of a title must fit one bug only. It used to close the first file that contained the text. The title a bug was created with now finds it even when the file name lost some characters, and so does a title with "й" or "ё" however the file name stores it. A bug that is not open is refused instead of being reported as closed.
- **Fixed:** two session summaries of one project within a minute are both kept. The second used to overwrite the first.

### 4.5.8
- **Fixed:** parallel sessions no longer lose tasks. Every MCP tool that writes now holds a lock file of the vault in `~/.config/obsidian-tracker/locks/`, so two servers on one vault cannot take the same task number or drop each other's board cards. A lock left by a dead process is taken over; while a live one holds it, each call waits about 30 seconds in its turn and then fails without changing anything. Edits made by hand in Obsidian, or by other programs, do not take the lock.
- **Fixed:** an unreadable board is an error, not an empty board that gets written back. The same goes for the README in `updateProject` and for task and decision numbers. The session log is appended to, never rewritten.
- **Changed:** notes are replaced in one step (temporary dot-file, then rename), so a crash cannot leave half a file. An updated note loses its creation date, Finder tags and access lists; a read-only note is still refused.
- **Fixed:** a failed write no longer leaves a task without a card or two active decisions.
- Restart running sessions after the update: a server on the old version does not know about the lock.

### 4.5.7
- **Fixed:** `deleteProject` can no longer delete the vault, the folder above it, or the whole archive. It joined the name to the path unchecked, so `..` or an empty name removed every project. `restoreProject` and `linkEntity` had the same hole: one could move a project out of the vault, the other edit a note outside the project. The paths go through the check that the other tools already had; `linkEntity` takes a bug name, not a path.
- **Fixed:** `archiveProject` and `restoreProject` change the status after the move, so a refused call leaves the project as it was, and a failed write of the status is an error.
- **Fixed:** `createProject` refuses when the dashboard, README or board already exists, before it writes anything. It used to reset the board and rewrite the README of a live project, and report success.

### 4.5.6
- **Fixed:** commits are tracked. `track-commit.sh` read `tool_output`, but the event field is `tool_response`, so no commit was ever recorded. The hash now comes only from git's own `[branch hash]` line.
- **Fixed:** the `PermissionRequest` hook works for the installed plugin: it knows the `mcp__plugin_obsidian-tracker_obsidian__*` names and returns `decision.behavior`, the format this event reads. `initVault` and `archiveProject` are no longer on the auto-allow list.
- **Fixed:** a fresh session is no longer reported as an orphan outside UTC: `session-startup.sh` read the UTC start time as local time.
- **Fixed:** after `/clear` the request to write a session summary reaches Claude (`additionalContext`); before, only the user saw it. If the session could not be written to the vault, the tracking file stays.
- **Fixed:** hook tests use a temporary `HOME` and no longer overwrite the real `~/.config/obsidian-tracker/config.json`.

### 4.5.5
- **Fixed:** Codex: no more duplicate skills. Codex turns every `commands/*.md` it can parse into a `source-command-*` skill of its own at install time, so 17 of the 19 commands showed up twice, next to the skill generated from the same command. The Codex manifest now declares `"commands": []`, which switches that migration off. Claude Code behaviour is unchanged.

### 4.5.4
- **Changed:** Codex: the generated skills are rebuilt by the current converter. Helper scripts now ship inside each skill and are called as `<this skill directory>/scripts/...`, not through repo-relative `plugins/obsidian-tracker/scripts/...` paths that do not exist once the plugin is installed. Command skills end with a `## Codex differences` note. Claude Code behaviour is unchanged.

### 4.5.3
- **Fix**: `listProjects` reported an empty vault whenever project dashboards could not be read. `scanProject` caught every error from `!Project Dashboard.md` and returned `null`, which the caller reads as "this directory is not a project" — so a permissions problem, or files evicted to iCloud and left `dataless`, looked exactly like "you have no projects". Only `ENOENT` is treated as "no dashboard" now; any other error propagates and the project is listed with `status: "Unreadable"` plus the underlying `error` code. Subprojects and archived projects are handled the same way, so one broken entry no longer removes the rest.

### 4.5.2
- **Fix**: the `PreCompact` hook never ran. It was `type: "prompt"`, and prompt hooks are rejected outside the REPL (`Prompt stop hooks are not yet supported outside REPL`) — so tracking state silently failed to survive `/compact`. Replaced with `hooks/pre-compact.sh` (`type: "command"`).
- PreCompact's output channel is **plain stdout**, not `hookSpecificOutput`: `PreCompact` is not a member of the `hookSpecificOutput` union and has no case in the output-mapping switch, so `additionalContext` would be dropped. Successful hooks' trimmed stdout is joined into the compaction summarizer's `customInstructions`. The script prints one plain-text line; no tracking file (or a malformed one) → prints nothing, exits 0, since even `{}` would land in the summarizer as a bogus instruction.
- **Docs**: hook table corrected against `plugin.json` — `Stop` and `SessionStart:clear` are command hooks (were documented as prompt), and the `PermissionRequest` hook was missing from the table entirely.

### 4.5.1
- **Fix**: `mcp/run-server.sh` installs `node_modules` whenever it's missing, not only when `dist/` is absent. A prebuilt-dist install (dist committed, deps not) skipped `npm install` and crashed the MCP server with `ERR_MODULE_NOT_FOUND` (`@modelcontextprotocol/sdk`) — surfaced to the client as MCP error -32000. Deps and build are now checked independently.

### 4.5.0
- **Refactor**: MCP server split — 24 tool handlers extracted from the 1900-line `index.ts` into `handlers.ts` with an injectable vault path; covered end-to-end by 40+ new vitest tests on a temp vault (83 vitest + 86 bats total)
- **Auto-build**: `.mcp.json` now launches `mcp/run-server.sh`, which builds `dist/` on first run — fresh installs work without a manual `npm install && npm run build`
- **Task ids zero-padded** to 3 digits (`TASK-007 - …`, like `DEC-007`) so files sort correctly; all lookups accept legacy unpadded names; `normalize-vault.mjs` pads existing files and rewrites board links
- **Race-safe creation**: task/decision id allocation and file writes run under a per-project lock + exclusive-create flag — concurrent calls can't collide or lose board entries
- **Session format contract**: entry rendering extracted to `renderSessionEntry()`; TS golden test + bats structure test pin the TS and bash formats together

### 4.4.0
- **Obsidian-safe filenames**: bug/task/decision titles and project names are sanitized before becoming filenames or `[[wiki-links]]` — characters Obsidian forbids (`* " \ / < > : | ?`) and link-breaking ones (`# ^ [ ]`) are replaced, trailing dots/spaces stripped, length capped. Fixes notes that mobile Obsidian / Sync refused to open.
- **Vault normalizer**: `scripts/normalize-vault.mjs [--dry-run]` renames existing files/folders with unsafe names and rewrites wiki-links that pointed to them.
- **Non-destructive board writes**: task operations no longer rebuild `Board.md` from scratch — frontmatter, custom sections with their items, and the Obsidian Kanban plugin's `%% kanban:settings %%` block are preserved.
- **Recursive search**: `search` now covers nested projects and `Sessions`/`Decisions` subfolders (was: top-level project files only); results capped at 100.
- **Fix**: frontmatter parser now reads dashed keys (`linked-tasks`, `superseded-by`) that the server itself writes.
- **Fix**: `updateTask` validates the target column instead of crashing on an unknown status.
- **Fix**: commit tracking hook now catches compound commands (`cd x && git commit`, `git -C path commit`).
- Project names can no longer escape the vault via `..`; removed unused `mcp/run-server.sh`.

### 4.3.3
- **Fix**: bundled MCP server `package.json`/`package-lock.json` version aligned with the plugin; `publish-plugin.py` now keeps them in sync automatically

### 4.3.2
- **Docs**: examples now use the renamed `awac-ai-agent-plugins` project slug

### 4.3.1
- **Fix**: tracking state is serialized as valid JSON when project names, goals, or actions contain quotes and backslashes

### 4.3.0
- **Auto-allow MCP tools via PermissionRequest hook**: `hooks/auto-allow-mcp.sh` returns `permissionDecision: allow` for 23 read-only and mutating MCP tools — no manual approval per tool call. Destructive tools (`deleteProject`, `deleteTask`, `restoreProject`) still require explicit approval. Override per-user via `ask`/`deny` rules in `~/.claude/settings.json` (see README → Permissions).

### 4.2.0
- **Reliable session save on /clear**: `session-clear.sh` now writes raw session directly to Obsidian vault via bash (no Claude dependency), then prompt hook enriches with semantic summary — guarantees data is saved even if Claude ignores the prompt
- **Prompt-based Stop hook**: Stop hook changed from `command` + `systemMessage` (unreliable) to `prompt` type — Claude actively processes task/bug/decision updates as part of its response turn
- **Backlog tasks in resume context**: `getResumeContext` now includes Backlog tasks alongside In Progress and Review — `/where-was-i` shows full picture instead of "Tasks: None"
- **Smarter suggested action**: distinguishes Continue (In Progress) / Review / Pick from backlog
- **CI removed**: GitHub Actions workflow deleted — pre-push hook runs the same tests locally
- **Pre-push test coverage check**: blocks push if changed source files lack corresponding test files

### 4.1.0
- **Silent Stop hook**: Stop hook now returns `{}` — zero noise in chat during work sessions
- Semantic review (action summaries, bug detection, decision recording) moved to `/track-stop` command and `SessionStart:clear` hook
- PostToolUse hooks continue to silently track file edits and commits as before
- Flow: `/track-start` → silent work → `/track-stop` or `/clear` adds semantics + saves

### 4.0.2
- **Fix**: shortened all hook `systemMessage` strings to 1-line prompts — verbose multi-paragraph instructions were leaking into user-visible chat
- Orphan recovery now saves data to `.claude/obsidian-orphan.json` instead of dumping JSON into the systemMessage
- Removed dead `TRACKING_DATA` variable from `session-clear.sh`

### 4.0.1
- Version bump (plugin.json only, README was not updated)

### 4.0.0
- **Decision Records (ADR)**: `addDecision`, `getDecision`, `closeDecision`, `supersedeDecision`, `listDecisions` MCP tools + `/decision-new`, `/decision-close`, `/decision-supersede`, `/decision-link` commands
- **Entity Linking**: `linkEntity` MCP tool links commits, PRs, decisions, and sessions to tasks, bugs, or decisions
- **Structured Session Summaries**: `addSessionSummary` creates machine-friendly summaries with linked entities; `/clear` now saves both session log and structured summary
- **Resume Context**: `getResumeContext` MCP tool + `/where-was-i` command — aggregates last session, active tasks, open bugs, and decisions
- **Project Lookup by Path**: `findProjectByLocalPath` MCP tool — matches projects by `localPath` frontmatter
- **Auto-track file edits**: PostToolUse:Edit/Write hooks capture edited filenames to tracking file (command-type, zero LLM overhead)
- **Auto-track commits**: PostToolUse:Bash hook captures git commit hashes to tracking file
- **Stop hook**: auto-reviews turn actions, logs bugs and decisions if significant
- **Orphan recovery**: SessionStart:startup detects stale tracking files (>5 min) from crashed/closed sessions and auto-saves them before starting a new session
- **Session-clear enhanced**: now calls `addSessionSummary` alongside `addSession` for structured data

### 3.3.1
- **Fix**: добавлен обязательный `hookEventName` в JSON-ответы всех SessionStart хуков — Claude Code v2.1.97+ валидирует схему и без этого поля показывал `hook error` на каждом запуске

### 3.3.0
- **Full MCP permissions in all commands**: every command now includes all 15 non-destructive MCP tools in `allowed-tools` — no manual approval needed for follow-up actions (e.g., `addBug` after `/projects`)
- Destructive tools (`deleteProject`, `deleteTask`) still require explicit approval

### 3.2.0
- **Smart project lookup**: `resolveProjectPath` recursively searches subprojects by short name — `addTask(project: "obsidian-tracker")` works without full path `awac-ai-agent-plugins/obsidian-tracker`
- **Subproject creation**: `createProject` now accepts `parent` parameter — `createProject(name: "Sub", parent: "Parent")` creates subproject in correct location
- **`deleteTask` tool**: Deletes task file and removes from Board.md kanban board
- **`updateProject` tool**: Update description, status, repository, localPath, or append markdown context to README
- **Task skill improvement**: `/task` now distinguishes actionable tasks from informational context — context goes to `updateProject`, tasks go to `addTask`

### 3.1.2
- Extracted inline tracking heredoc to `scripts/start-tracking.sh` — eliminates Claude Code security prompts for `$()` and brace patterns
- Updated `/projects`, `/track-start`, `/project-bug` to use external script

### 3.1.1
- Fix: explicit ban on `&nbsp;` in `/projects` table output — terminal doesn't render HTML entities

### 3.1.0
- Subproject tree: `listProjects` scans subdirectories for subprojects (detected by `!Project Dashboard.md` or `README.md`)
- `/projects` renders tree with `X.Y` numbering (e.g., `4.1`, `4.2`)
- Bug lifecycle: `closeBug` MCP tool + `/bug-close` command
- `listProjects` now counts only open bugs (reads file content to check status)
- `getProject` returns structured bug objects with `title`, `status`, `priority` instead of plain strings
- Fixed missing `allowed-tools` in commands: `project-bug`, `project-new`, `session-log`, `track-stop`
- All MCP tools now listed in `allowed-tools` of every command that uses them

### 3.0.0
- Task management: `addTask`, `updateTask`, `listTasks` with kanban board integration
- Project lifecycle: `archiveProject`, `restoreProject`, `deleteProject`
- `listProjects` now supports `includeArchived` parameter, `_archive/` folder
- New commands: `/task`, `/done`, `/today`, `/pulse`, `/import`, `/project-archive`

### 2.3.0
- SessionStart hooks converted from `prompt` to `command` type (bash scripts in `hooks/`)
- Hooks no longer error when MCP server is unavailable — graceful degradation
- Added `hooks/session-clear.sh`, `hooks/session-resume.sh`, `hooks/session-startup.sh`

### 2.2.0
- `allowed-tools` in all 7 commands — MCP tools, Bash, Read auto-approved without manual confirm
- Tracking file creation via `Bash(cat <<EOF)` instead of Write tool (Write requires prior Read for new files)
- MCP tools (`getConfig`, `listProjects`, `getProject`, `addSession`, `addBug`) in allowed-tools
- Scoped `rm` permission: only `.claude/obsidian-tracking.json`

### 2.1.1
- Fixed MCP server not loading: changed command format to use `node` with `${CLAUDE_PLUGIN_ROOT}` instead of relative shell script path

### 2.1.0
- Added hooks for auto-tracking

### 2.0.0
- Initial release with MCP server and auto-tracking hooks
