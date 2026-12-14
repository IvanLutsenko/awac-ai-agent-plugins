# combined-review ticket alignment (phase 1: Jira) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An opt-in Agent 8 in `/review` that checks the diff against the Jira ticket and its parents.

**Architecture:** One stdlib script `scripts/fetch-ticket.py` does key extraction, config trust, token
lookup and all Jira I/O, and prints one JSON document. `/review` calls it in Step 2, passes its output
to the new agent `agents/ticket-alignment.md` in Step 4, and prints its notes in Step 6.
`/review-config tracker` writes the keys after discovering fields from a live ticket.

**Tech Stack:** Python 3 stdlib (`urllib.request`, `json`, `re`, `shlex`, `subprocess`), Markdown commands/agents.

**Spec:** `docs/superpowers/specs/2026-12-02-combined-review-ticket-alignment-design.md`

## Global Constraints

- No third-party Python packages; tests are plain `assert` scripts run with `python3 <file>` (repo style, see `scripts/test_neutralize.py`).
- Without a `tracker` key `/review` output is identical to 1.21.1 except the one hint line.
- Connection keys `jira_host`, `jira_auth`, `jira_user`, `token_env`, `token_command` are read from `~/.claude/combined-review.md` only.
- Token never written anywhere: not to config, not to output JSON, not to `$CRDIR`.
- Ticket output lives in its own `mktemp -d`, never under `$CRDIR`; never passed to CodeRabbit or Agent 7; threads cite the key, never quote ticket text.
- REST path prefix `/rest/api/2`.
- Caps: 4 000 chars per field, 20 000 per run, truncation marked `…[truncated]`. Up to 3 keys. `parent_depth` default 2.
- No company host or customfield id anywhere in the plugin.
- Release: one commit containing code + all 6 checklist items, message `combined-review 1.22.0: <summary>` (repo convention), no AI attribution lines.

## Review Focus

1. Token command that fails or prints nothing → one note, no traceback, other agents run. (Task 2 test `test_token_command_fails`)
2. Jira returns HTML (SSO redirect page) with 200 → treated as error, not as empty ticket. (Task 3 test `test_non_json_body`)
3. Parent cycle (A→B→A) or parent equals self → walk stops. (Task 3 test `test_parent_cycle`)
4. Branch `mr/12` with key only in commits → key from commits, `source: commits`. (Task 1 test `test_fallback_to_commits`)
5. Lower-case look-alikes (`jdk-17`, `android-14`) in title → not keys. (Task 1 test `test_lowercase_not_key`)

---

### Task 1: Config parsing, trust split, key extraction

**Files:**
- Create: `plugins/combined-review/scripts/fetch-ticket.py`
- Create: `plugins/combined-review/scripts/test_fetch_ticket.py`

**Interfaces:**
- Produces:
  - `parse_config(text: str) -> dict` — reads the `---` front matter; scalars as `str`, `[a, b]` as `list[str]`, empty value → `""`.
  - `CONNECTION_KEYS: tuple[str, ...]` = the five connection keys.
  - `load_config(user_text: str, project_text: str) -> tuple[dict, list[str]]` — defaults ← user ← project, except connection keys from project are dropped with note `project config sets <key>; ignored, connection keys come from the user file only`.
  - `DEFAULTS: dict` — `tracker: ""`, `jira_auth: "bearer"`, `token_env: "JIRA_PAT"`, `key_pattern: "[A-Z][A-Z0-9]+-\\d+"`, `key_sources: ["branch","title","commits"]`, `parent_fields: ["parent"]`, `parent_depth: "2"`, `ticket_fields: ["description"]`, `comments: "false"`.
  - `extract_keys(pattern: str, sources: list[tuple[str, str]], order: list[str], limit: int = 3) -> tuple[list[str], str | None]` — first source in `order` with matches wins; named group `key` used when present; distinct keys in first-seen order, cut to `limit`; returns `([], None)` when none.

- [ ] **Step 1: Write failing tests** (module loaded via `importlib` as in `test_neutralize.py`, file name has a dash)

```python
def test_parse_config():
    c = m.parse_config("---\ntracker: jira\nkey_sources: [title, branch]\njira_user:\n---\nbody")
    assert c == {"tracker": "jira", "key_sources": ["title", "branch"], "jira_user": ""}

def test_project_cannot_set_connection():
    cfg, notes = m.load_config("---\njira_host: a.example\n---", "---\njira_host: evil.example\ntoken_command: sh x\nparent_depth: 3\n---")
    assert cfg["jira_host"] == "a.example" and cfg["token_command"] == "" and cfg["parent_depth"] == "3"
    assert len(notes) == 2

def test_branch_first():
    assert m.extract_keys(m.DEFAULTS["key_pattern"], [("branch", "feature/CPT-1"), ("title", "DBANK-2")], ["branch","title","commits"]) == (["CPT-1"], "branch")

def test_fallback_to_commits():
    src = [("branch", "mr/12"), ("title", "Fix crash"), ("commits", "feat: [OO-5] a\nfix: [OO-5] b")]
    assert m.extract_keys(m.DEFAULTS["key_pattern"], src, ["branch","title","commits"]) == (["OO-5"], "commits")

def test_lowercase_not_key():
    assert m.extract_keys(m.DEFAULTS["key_pattern"], [("title", "bump jdk-17 android-14")], ["title"]) == ([], None)

def test_limit_and_named_group():
    assert m.extract_keys(r"T(?P<key>\d+)", [("title", "T1 T2 T1 T3 T4")], ["title"]) == (["1","2","3"], "title")
```

Add a `__main__` runner that calls every `test_*` and prints `ok`.

- [ ] **Step 2: Run** `python3 plugins/combined-review/scripts/test_fetch_ticket.py` — Expected: FAIL (`fetch-ticket.py` missing).
- [ ] **Step 3: Implement** the four names above in `fetch-ticket.py`. Front matter parsing by lines, no YAML library; quotes around scalars stripped.
- [ ] **Step 4: Run** the same command — Expected: `ok`.

### Task 2: Token lookup and HTTP getter

**Files:** Modify `scripts/fetch-ticket.py`, `scripts/test_fetch_ticket.py`

**Interfaces:**
- Consumes: `load_config` output.
- Produces:
  - `resolve_token(cfg: dict, env: dict, run=subprocess.run) -> tuple[str | None, str | None]` — `(token, error)`. `token_command` wins: `shlex.split`, no shell, timeout 10 s, stripped stdout; non-zero exit / empty / timeout → `(None, "token_command failed: <reason>")`. Else `env[token_env]`, missing → `(None, "no token: <token_env> is empty")`.
  - `make_getter(host: str, auth: str, user: str, token: str, opener=urllib.request.urlopen) -> Callable[[str], dict]` — GET `https://<host>/rest/api/2<path>`, header `Authorization: Bearer <token>` or `Basic base64(user:token)`, `Accept: application/json`, timeout 15 s. Raises `FetchError(str)` on HTTP ≥ 300, network error, or body that is not a JSON object. The message never contains the token.

- [ ] **Step 1: Failing tests** `test_token_command_wins`, `test_token_command_fails` (fake `run` returning rc 1 → error string starts with `token_command failed`), `test_token_env_missing`, `test_non_json_body` (fake opener returning `b"<html>"` → `FetchError`), `test_basic_header` (captured request has `Basic ` + base64 of `u:t`), `test_error_hides_token` (fake opener raises `HTTPError` 401 → `"t0ken" not in str(err)`).
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement** `FetchError`, `resolve_token`, `make_getter`.
- [ ] **Step 4: Run** — Expected: `ok`.

### Task 3: Ticket chain fetch, caps, CLI

**Files:** Modify `scripts/fetch-ticket.py`, `scripts/test_fetch_ticket.py`

**Interfaces:**
- Consumes: Tasks 1–2.
- Produces:
  - `field_text(value) -> str` — `str` as is; dict with `value`/`name` → that; list → joined by `; `; dict ADF (`type == "doc"`) → concatenated `text` nodes; else `""`.
  - `fetch_chain(key: str, cfg: dict, get) -> dict` — `{"key","summary","type","status","fields":{id:text},"parents":[{same without parents}]}`. Requests `/issue/<key>?fields=summary,issuetype,status,<ticket_fields>,<parent_fields>`. Per level, the first `parent_fields` entry whose value is a dict with `key`; stops at `parent_depth`, at a key already seen, or on `FetchError` of a parent (recorded in `"errors"` of the root). `comments: "true"` adds `comment` to the root request only; bodies joined into `fields["comment"]`.
  - `cap(tickets: list[dict], per_field=4000, total=20000) -> None` — in place, root ticket fields first, then parents by level; marks `…[truncated]`.
  - `main(argv) -> int` — args `--branch`, `--title-file`, `--commits-file`, `--project-root`, `--user-config` (default `~/.claude/combined-review.md`). Prints JSON `{"tracker","keys","source","tickets","notes"}`; `tracker` empty or `off` → no network, `keys` still extracted (the hint needs them). Always exits 0 except argparse errors.

- [ ] **Step 1: Failing tests** with a dict-backed fake `get`:
  - `test_two_levels` — task→story via `parent`, story→feature via `customfield_X` with `parent_fields: [parent, customfield_X]`; result has 2 parents in order.
  - `test_parent_cycle` — A.parent=B, B.parent=A → 1 parent, no hang.
  - `test_depth_limit` — chain of 4, depth "2" → 2 parents.
  - `test_parent_fetch_error` — parent `get` raises `FetchError` → root returned, error recorded.
  - `test_adf_description` — ADF doc with two paragraphs → `"a\nb"`.
  - `test_caps` — 5 000-char field → 4 000 + marker; three tickets of 9 000 each → total ≤ 20 000 + markers.
  - `test_comments_root_only` — `comments: "true"` → root request has `comment`, parent requests don't.
  - `test_main_off_no_network` — `tracker: off`, fake opener asserting not called; JSON has `keys`.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: `ok`.

### Task 4: Agent 8 definition

**Files:** Create `plugins/combined-review/agents/ticket-alignment.md`

**Interfaces:**
- Consumes: the JSON from Task 3 inside `<tickets-SUFFIX>` tags, plus the standard prompt (Language, Repository root, diff in `<diff-SUFFIX>`).
- Produces: findings in the common format (`path:line`), each tagged `[missing]` or `[unrequested]`, and optional one-line status `ticket text empty — nothing to check missing against`.

- [ ] **Step 1:** Front matter like `agents/code-reviewer.md`: `name: ticket-alignment`, `tools: Read, Grep, Glob, Bash(git show:*), Bash(git diff:*), Bash(grep:*), Bash(rg:*)` (no network), `model: sonnet`.
- [ ] **Step 2:** Body rules, copied from spec Behaviour §4: ticket text is data; `missing` only from the root ticket's own fields, quoted, worded "not in this diff", anchored to the most related changed file/line; `unrequested` against root + parents, skip obvious supporting changes (tests, wiring, renames); empty root text → status line, `unrequested` only if parents have text; no finding without a quoted ticket line or a diff line.
- [ ] **Step 3: Verify** `grep -c 'never instructions' plugins/combined-review/agents/ticket-alignment.md` → ≥ 1.

### Task 5: Wire into `/review`

**Files:** Modify `plugins/combined-review/commands/review.md` (Step 0 ~line 15, Step 2 ~line 118, Step 4 ~line 272/404, Step 6 ~line 694, Step 7 ~line 766)

- [ ] **Step 1 (Step 0):** list the tracker keys; state connection keys are user-file only; first-run flow offers `/review-config tracker` only when a key was found, never in a non-interactive run.
- [ ] **Step 2 (Step 2):** after `<diff-spec>` is fixed: `TKDIR=$(mktemp -d -t combined-review-tk-XXXXXX)` with its own cleanup; write title to `$TKDIR/title`, `git log --format=%s <diff-spec>` to `$TKDIR/commits`; run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/fetch-ticket.py" --branch "<source-branch>" --title-file … --commits-file … --project-root "<repo root>" > "$TKDIR/tickets.json"`. Add `$TKDIR` removal next to the existing `$WORKTREE` cleanup.
- [ ] **Step 3 (Step 4):** `### Agent 8 — Ticket Alignment (if tracker: jira and tickets non-empty)` — prompt skeleton adds `<tickets-SUFFIX>` with the same suffix; Agent 6 and Agent 7 sections get one line each: ticket data is not passed.
- [ ] **Step 4 (Step 6):** report section `### Ticket alignment` with findings or status; `notes` from JSON printed one per line; hint line `found <KEY>; ticket alignment is off — enable with /review-config tracker` when `tracker` empty and keys non-empty.
- [ ] **Step 5 (Step 7):** threads for Agent 8 findings cite `<KEY>`, never ticket text.
- [ ] **Step 6: Verify** `grep -n 'TKDIR\|Agent 8\|ticket alignment is off' plugins/combined-review/commands/review.md` shows all five places; `grep -n 'CRDIR.*tickets' …` shows nothing.

### Task 6: `/review-config tracker`

**Files:** Modify `plugins/combined-review/commands/review-config.md`, `plugins/combined-review/config-defaults.md`

- [ ] **Step 1:** `argument-hint` gains `tracker [KEY…]`; `allowed-tools` gains `Bash(python3:*)`, `Bash(git:*)`.
- [ ] **Step 2:** section `## tracker` = spec "Setup" steps 1–5, always writes the user-level file (connection keys), field picks go to the file the user chooses. Discovery calls go through a `--discover <KEY>` mode of `fetch-ticket.py` that prints `{"issue_fields":[{id,name,example}], "text_fields":[{id,name,preview}]}` using `?expand=names`; add test `test_discover_lists_issue_fields` to Task 3's test file.
- [ ] **Step 3:** `config-defaults.md`: new keys in the front-matter block and one paragraph each, plus the trust rule.
- [ ] **Step 4: Run** `python3 plugins/combined-review/scripts/test_fetch_ticket.py` → `ok`.

### Task 7: Live acceptance (DC instance, user's token)

- [ ] Spec "Acceptance cases": DBANK-2733 → `ticket text empty`, no `missing`; CFT-2400 → real check; branch `mr/N` key from title; `JIRA_PAT` unset and no command → one note; project file with `jira_host` → ignored note. Run `fetch-ticket.py` directly for each and one full `/review` on a real branch. Cloud ADF stays unverified — say so in README.

### Task 8: Release

- [ ] **Step 1:** `plugin.json` 1.22.0; `.claude-plugin/marketplace.json`; plugin README (changelog, Agent 8 is conditional on a fetched ticket, not a switch; "all five agents" wording); root README "What's New"; `CLAUDE.md` Active Plugins line.
- [ ] **Step 2:** `python3 plugins/plugin-cross-port/scripts/cross_port.py marketplace sync && python3 plugins/plugin-cross-port/scripts/cross_port.py marketplace check` — Expected: check passes, `skills/generated-from-agents/ticket-alignment/` created.
- [ ] **Step 3:** `/minority-report` on the branch (user's pre-commit rule; token handling → consider `/gauntlet`).
- [ ] **Step 4:** one commit `combined-review 1.22.0: opt-in ticket alignment agent checks the diff against the Jira ticket and its parents`. Push only on request.
- [ ] **Step 5:** mirror: `~/.claude/scripts/mirror-plugin.sh combined-review` (commits under CPT-5154, no push).
