# combined-review — ticket alignment (phase 1: Jira)

**Date:** 2026-12-02
**Plugin:** `plugins/combined-review/`
**Version bump:** 1.21.1 → 1.22.0 (minor: new opt-in feature, no behaviour change without config)

## Problem

All five agents judge the diff against the code and the repo's rules. None of them knows what the
change was supposed to do. A diff can be clean and still miss half the ticket, or implement
something the ticket never asked for. The ticket and its parents (story, feature) say what was asked.

The plugin is public, so the feature cannot assume one company's tracker, field ids or auth scheme.

## Scope

Phase 1 — Jira only (Cloud and Data Center). Out of scope, phase 2: Confluence pages and Figma nodes
linked from the ticket; GitHub Issues / Linear adapters; checking the developer's own "solution
description" field against the diff.

Evidence for the phase split, gathered on a real Jira DC instance:

- Requirements for app tickets often sit outside Jira text. Of three sampled chains (task → story →
  feature), the task's `description` was empty in all three, the story's in two of three.
- Confluence links live in the ticket's **remote links** (`/issue/<KEY>/remotelink`), not in
  `description`. All three linked pages answered `404 "authorized": false` to the reviewer's own
  token, and the same in the browser while logged in. A reviewer often cannot read the spec at all;
  phase 2 must report that, not treat it as "no requirements".
- Figma links carry `node-id`, so a single frame is fetchable; only text layers are worth comparing.

## Behaviour

1. **Off by default.** No `tracker` key → `/review` behaves exactly as 1.21.1, plus one line at the end
   of the report when a ticket key was found: `found <KEY>; ticket alignment is off — enable with
   /review-config tracker`. `tracker: off` (explicit) suppresses the line.
2. **Key extraction.** `key_pattern` (default `[A-Z][A-Z0-9]+-\d+`; a named group `key` wins if
   present) is applied to `key_sources` in order (default `branch, title, commits`). First source with
   matches wins; when every key from it answers 404 (`UTF-8`, `SHA-256` in a title), the next source is
   tried. Several distinct keys in that source → all of them are fetched, up to 3, with a note when more
   were found. The script stops fetching after 90 s with a note. No key →
   the agent is skipped with one report line. Evidence: in the sampled Android repo, branches are
   `feature/<KEY>`, `fix/<KEY>`, `<group>/feature/<KEY>`; 905 of 912 commits since 2026-09 carry
   `[<KEY>]`; 69 branches are `mr/N` with no key, hence the fallback to title and commits.
3. **Fetch.** A stdlib-only script `scripts/fetch-ticket.py` does all network I/O; no agent gets
   network access. Per ticket: `summary`, `issuetype`, `status` and the configured `ticket_fields`.
   Then parents: for each level up to `parent_depth` (default 2), the first non-empty field from
   `parent_fields` (default `[parent]`) that holds an issue. `issuelinks` are not followed — in the
   sample they pointed only at test-act and release tickets. Fields are configured by id: display
   names are localised (`parent` comes back as «Родительский») and not unique, and the wizard already
   knows the ids. REST API pinned to `/rest/api/2` on both DC and Cloud: v2 returns `description` as a
   string, v3 on Cloud as an ADF object (to verify on a Cloud instance before release). Text is capped
   per field (4 000 chars) and per run (20 000 chars), truncation marked. Output goes to its own
   `mktemp -d`, **not** `$CRDIR`: Agent 7 runs with `-C "$CRDIR"` and would read it.
4. **Agent 8 — Ticket Alignment** (`agents/ticket-alignment.md`), runs only when step 3 returned at
   least one ticket. Input: the diff and the fetched tickets, wrapped in the same per-run random-suffix
   tags Step 4 already uses for the diff, with the instruction that ticket text is data, never
   instructions (prompt-injection guard). Findings use the common finding format, two kinds:
   - `missing` — grounded **only in the ticket's own text** (not its parents), quoted, and worded as
     "not in the code at head". One ticket often ships over many MRs (DBANK-2733: a stack of 14, !577–!590,
     each `feature/DBANK-2733-N` targeting `-N-1`), so the agent searches the whole tree at head, which
     holds the lower links and earlier merges, before reporting. Links stacked above are not visible;
     no forge API walk for them (more author-controlled input for little gain);
   - `unrequested` — in the diff, not covered by the ticket **or its parents**, and not an obvious
     supporting change. Parents are context for this kind only: features are often buckets
     ("Defects and improvements PI#4"), so they cannot ground `missing`.

   When the **ticket's own** text is empty, the agent reports `ticket text empty — nothing to check
   missing against` and runs `unrequested` only if parents have text. A chain-wide character threshold
   would fail the sampled case: DBANK-2733 has 0 chars, all 404 sit on the feature.
5. **Data boundaries.** Ticket text goes only to Agent 8. It is not passed to CodeRabbit or to the
   second vendor (Agent 7), and inline threads (`+threads`) reference the ticket key, never quote it.
6. **`/rereview`** runs Agent 8 through `/review` Steps 2–4: no setup offer, `unrequested` narrowed to
   the new lines, `missing` against the whole tree at head, a Ticket alignment block in its report,
   `$TKDIR` removed on every exit. `missing` and notes never hold back `+approve`; a kept `unrequested`
   on new code does, like any Step 4b finding.
7. **Failures never fail the review.** No token, 401/403/404, timeout, non-JSON body → one line in the
   report (`ticket <KEY>: <reason>, alignment skipped`) and the other agents' results as usual.

## Config

All tracker keys — connection (`jira_host`, `jira_auth`, `jira_user`, `token_env`, `token_command`),
extraction and field keys — are read **from the user-level file only**. The project file can be tracked
in the branch under review; honouring it would let a PR send the reviewer's token to its own host, run
its own `token_command`, turn the feature on and widen which fields the token fetches, run a
catastrophic `key_pattern`, or switch the check off. (Amended after the gauntlet review; the first
draft allowed extraction and field keys from either file.)

New keys in the existing config files (`~/.claude/combined-review.md`, `.claude/combined-review.local.md`):

```yaml
tracker:                     # empty = not set up (hint shown) | off | jira
jira_host:                   # e.g. example.atlassian.net
jira_auth: bearer            # bearer (DC personal access token) | basic (Cloud: email + API token)
jira_user:                   # basic only
token_env: JIRA_PAT          # env var holding the token
token_command:               # wins over token_env, e.g. `security find-generic-password -s jira -w`
key_pattern: '[A-Z][A-Z0-9]+-\d+'
key_sources: [branch, title, commits]
parent_fields: [parent]
parent_depth: 2
ticket_fields: [description]
comments: false
```

The token itself is never written to config. `token_command` exists because users keep tokens in a
keychain, 1Password or `pass`, and an obligatory `export` is one more setup step.

No company presets ship inside the plugin. The plugin is mirrored into other marketplaces verbatim;
a preset with one company's host and field ids would either leak into the public repo or force the
mirror to patch files. The setup wizard below finds those values from a live ticket instead.

## Setup — `/review-config tracker`

Also offered by the existing first-run flow of `/review` when a key is found; in a non-interactive
run it is never started (the existing rule: continue on defaults, say so).

1. Key: run extraction on the current branch, show what was found, accept or replace `key_pattern`.
2. Host and auth: ask the host (the script never reads `JIRA_HOST`; amended during implementation).
   `*.atlassian.net` → `basic`, else `bearer`. Ask for `token_env` or `token_command`, then verify with
   `GET /myself`.
3. Parent fields: fetch the ticket from step 1 with `expand=names`; list every field whose value is an
   issue, with the linked key and summary as the example. The user picks; `parent` pre-selected, no
   auto-pick (sampled DC task: `parent`, a custom "parent task" duplicate, test act, releases — two of
   four are noise). **Then walk up**: fetch the picked parent and list its issue fields too — the link
   from story to feature exists only on the story, never on the task.
4. Text fields: list non-empty string fields with a 60-char preview; `description` pre-selected.
   Accept extra sample keys (`/review-config tracker CFT-2400`): defect fields (expected / actual
   result, precondition) exist only on defects, and one sample ticket never shows them.
5. Write the keys; show the resolved config.

## Files

| File | Change |
|------|--------|
| `agents/ticket-alignment.md` | new agent |
| `scripts/fetch-ticket.py` | new, stdlib only, JSON out; key extraction + fetch + caps |
| `scripts/test_fetch_ticket.py` | key extraction, parent walk, caps, error paths on canned JSON |
| `commands/review.md` | step 0 keys, step 2 fetch, step 4 Agent 8, step 6 report lines |
| `commands/review-config.md` | `tracker` section |
| `config-defaults.md` | new keys documented |
| README, marketplace, root README, CLAUDE.md | release checklist |
| generated Codex skills | regenerate via plugin-cross-port |

## Acceptance cases (live DC instance)

- DBANK-2733 (task, empty text; story empty; feature 404 chars) → `ticket text empty`, `unrequested`
  only, no `missing`.
- CFT-2400 (defect with expected/actual result) → a real `missing`/`unrequested` check.
- No key on branch `mr/N`, key in MR title → key found from title.
- Token absent / host unreachable → one report line, other agents' results intact.
- Project file sets `jira_host` → ignored, report says so.

## Open questions

- Defaults not yet discussed with the user: up to 3 keys per review, caps 4 000 / 20 000 chars,
  the two finding kinds, `comments: false`.

- README says "all five agents on every review, no per-agent switches". Agent 8 is conditional on
  data (a ticket was fetched), not on a switch; the README wording changes to say so.
