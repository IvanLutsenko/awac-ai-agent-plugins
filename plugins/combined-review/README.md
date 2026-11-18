# Combined Review Plugin

Multi-agent code review with CodeRabbit CLI integration.

**Version:** 1.23.0

---

## Installation

**Claude Code:**
```bash
/plugin marketplace add https://github.com/IvanLutsenko/awac-ai-agent-plugins
/plugin install combined-review
```

**Codex CLI:**
```bash
codex plugin marketplace add IvanLutsenko/awac-ai-agent-plugins
codex plugin add combined-review@awac-ai-agent-plugins
```

Optional (for full functionality):
```bash
# Install CodeRabbit CLI
curl -fsSL https://cli.coderabbit.ai/install.sh | sh

# Authenticate (opens browser)
coderabbit auth login
```

### What CodeRabbit is, and when not to use it

CodeRabbit is a third-party AI reviewer with its own CLI. It is not part of this plugin and not an
agent: it reads the same diff independently, on someone else's model, and its findings are merged
into the report after deduplication. Its value is exactly that independence — twice this month it
flagged something the agents missed, and once it was wrong in a way the agents proved wrong.

**It uploads the diff to CodeRabbit's servers.** For a private or corporate repository that is a
decision to make deliberately, not a default to inherit: set `coderabbit: off` in the config and the
plugin never calls it — no prompt, no upload, no CodeRabbit section in the report.

The free tier caps a review at 150 changed files; beyond that the run is split by directory, and the
report says which paths, if any, fell outside the split. Without CodeRabbit the review runs on the
five agents.

---

## Quick Start

```bash
/review                                    # Uncommitted changes
/review 123                                # GitHub PR / GitLab MR by number (forge auto-detected from origin)
/review !22                                # GitLab MR explicitly
/review !22 +threads                       # ...and post findings as inline resolvable MR threads
/review 123 +threads                       # same on a GitHub PR
/review feature/CPT-3617 feature/CPT-3600  # Branch diff
/review feature/X to feature/Y            # Same (with "to")
/review --base main                        # Current branch vs main
```

### Optional agents

```bash
/review feature/X feature/Y +comments     # Add comment analysis
/review feature/X feature/Y +types        # Add type design analysis
/review feature/X feature/Y +simplify     # Add code simplification
/review feature/X feature/Y all           # Run all agents
```

### Setup: `/review-config`

```bash
/review-config            # interactive setup, writes ~/.claude/combined-review.md
/review-config --project  # same, but writes .claude/combined-review.local.md in this repo
/review-config --show     # print the resolved config and where each value came from
```

On the first `/review` with no config anywhere, the command offers this setup and takes defaults if
you decline.

### Re-review: `/rereview`

Follow-up to `/review ... +threads` — checks whether **your own** unresolved threads were
actually fixed in the new revision, then resolves them and approves. GitHub PRs and GitLab MRs.

```bash
/rereview !158                # report only: per-thread ✅ / ⚠️ / ❌ / 🕓 verdicts
/rereview !158 +resolve       # ...and resolve the confirmed ones
/rereview !158 +approve       # ...and approve the MR
/rereview 42 +approve         # same on a GitHub PR
/rereview !158 +agents        # one agent per file instead of inline checking
/rereview                     # PR/MR of the current branch
```

Verdicts come from the code at the head revision, not from replies: GitLab's *"changed this line in
version N of the diff"* auto-note and GitHub's `isOutdated` both fire on any line shift or file move,
and "исправил" is a claim, not evidence.

---

### Sweeps: `/review-sweep` and `/author-sweep`

```bash
/review-sweep          # every open PR/MR where you are a reviewer: report only
/review-sweep +post    # ...and post what you confirm (threads, replies, resolves, approvals)
/author-sweep          # every open PR/MR you authored: what needs a fix, a reply, or waits on the reviewer
```

`/review-sweep` sorts each PR/MR by what it needs: an untouched one gets `/review`; one where you have
open threads gets `/rereview`, and when commits were pushed after the head you reviewed,
`/review --since <that head>` — a review of just that delta, minus whatever came in with a merge of
the target. "The head you reviewed" is what the forge recorded (your approval, the commit your threads
were opened against), not the time of your last reply. A reply from the author while you were waiting
puts the PR/MR back on your list; drafts and very large ones are held with a reason; every PR/MR ends
up in exactly one bucket of the report.

Each review runs as its own headless session (`claude -p`), three at a time, so it keeps its five
agents and needs no terminal multiplexer. A session that crashed or timed out is reported as "not
reviewed", never as "no findings". Without `claude` on PATH the sweep runs the same steps one after
another in the current session. Nothing goes to the forge without `+post` and your confirmation.
`/review-sweep +panes` (herdr only) opens the same reviews as interactive sessions in panes instead,
three per workspace; their reports stay in the panes.

```bash
/review 123 --since <sha>   # the same delta review, by hand
```

`/author-sweep` is the other side: per unresolved thread on your own PRs/MRs — unanswered and
unfixed, fixed without a reply, promised but not fixed, waiting on the reviewer (with its age), or
pushed back — checked against the code at the head, with the fix or the reply drafted. Only threads
from reviewers and project members are acted on; it shows the diff before every push, checks that the
push landed before replying, and never resolves a thread on your own PR/MR.

## Default Agents (5)

| Agent | Focus | Model |
|-------|-------|-------|
| **code-reviewer** | CLAUDE.md compliance, bugs, logic errors, code quality | Sonnet |
| **git-historian** | Git blame, history, reverted fixes, parallel work conflicts | Sonnet |
| **silent-failure-hunter** | Empty catches, swallowed errors, broad exceptions, silent fallbacks | Sonnet |
| **test-analyzer** | Test coverage quality, missing error/edge case tests | Sonnet |
| **security-reviewer** | Secrets, injection, authn/authz, insecure storage and transport, unsafe crypto | Sonnet |
| **CodeRabbit** | Independent review by a third-party service (if its CLI is installed) | External |

## Optional Agents

| Agent | Trigger | Focus |
|-------|---------|-------|
| Comment Analyzer | `+comments` | Comment accuracy vs code, stale TODOs |
| Type Design Analyzer | `+types` | Encapsulation, invariants, enforcement |
| Code Simplifier | `+simplify` | Simplification without losing functionality |

---

## Configuration

Two files, neither inside the plugin — updating or reinstalling it never touches your settings:

- `~/.claude/combined-review.md` — user-level, applies in every repo
- `.claude/combined-review.local.md` — project-level, overrides the user file key by key

Each key resolves separately: project file → user file → default. Write them with `/review-config`,
or by hand as YAML frontmatter:

```yaml
---
language: system    # system | en | ru | uk
model: sonnet       # sonnet | opus | haiku | inherit
coderabbit: auto    # auto | off
voice:              # empty | path to a style file (used by +threads only)
rules:              # empty | path to a file of review rules kept outside the repo
---
```

- **`language`** — language of the final report. `system` auto-detects from CLAUDE.md or your locale.
  Agents get the resolved language up front and return their findings already in it — nothing is
  translated afterwards. Code, file paths, identifiers and CLI commands stay as they are regardless
  of language.
- **`model`** — model the review subagents run on. `opus` goes deeper and burns a personal plan
  faster, `haiku` is cheap and shallow, `inherit` leaves every agent on the model it declares.
- **`coderabbit`** — `auto` uses the CLI when it's installed and authenticated, `off` skips the check
  entirely (no install prompt, no CodeRabbit section). Credentials stay with the CLI
  (`coderabbit auth login` / `coderabbit auth status`); the plugin stores none.
- **`voice`** — empty by default. Set it to a file describing how you write review comments
  (e.g. `~/.claude/skills/my-voice/SKILL.md`) and `+threads` rewords every posted thread by it:
  the claim first in your words, then the line and scenario as evidence. What is found and the
  terminal report don't change. Personal, so keep it in the user-level file.
- **`rules`** — empty by default. Set it to a file of review rules the repo's `CLAUDE.md`/`AGENTS.md`
  don't carry — limits stricter than the linter, an MR size budget, team conventions. The path is `~/…`
  or absolute and must lie outside the repository; a relative path or a file inside the checkout is
  refused, since the branch under review could rewrite it. The key is read from the user-level file, or
  from the project file only while git doesn't track it. `code-reviewer` checks the diff against the
  file and every agent cites it as reviewer rules; the repo policy wins where the two disagree. The
  report names the file used, or why it was not applied, and lists the contradictions.
There is no key for the agents: all five run on every review, security included. Which one pays off
changes per diff — in two runs on this plugin's own code the decisive finding came from a different
agent each time, and the one that reported nothing had spent its pass disproving four claims that
would otherwise have shipped as findings.

**What it costs.** Five agents read the same diff, so a review is roughly five times the tokens of a
single pass, plus CodeRabbit if it runs, and that multiplies again on every shard of a large diff.
The lever is the model, not a shorter roster: `haiku` for a cheap sweep, `sonnet` by default, `opus`
when the diff is worth it. On Codex the `model` key does nothing — Codex has no per-sub-agent model
selection, so set the model for the whole session (`model =` in `~/.codex/config.toml`, or `-m` at
launch) and let the agents inherit it.

The shipped defaults are in `config-defaults.md`.

---

## How It Works

1. **Parse arguments** — determine mode (PR/MR / branch diff / uncommitted)
2. **Gather diff** — via `gh pr diff`, `glab mr` (GitLab), `git diff`, or `git diff branch1...branch2`
3. **Check CodeRabbit** — install if missing (with user consent), check auth
4. **Launch agents in parallel** — 5 default + CodeRabbit + optional
5. **Score and filter** — scope map, evidence rule, falsifiability gate, deduplicate
6. **Report** — grouped by severity, every finding with `file:line`

### What gets a finding dropped

Three sieves, all mechanical — each one can be checked by the reader:

- **Scope map.** The cited `file:line` must be a line this diff added or changed, checked by
  `scripts/filter-findings.py` rather than by eye: it prints `[KEEP ]`, `[MOVED]` (wrong line, quoted
  code found on a line that is in the map — the finding moves there), `[DROP ]` with the reason, or
  `[?????]` when a finding carries no `file:line` at all, and exits non-zero if anything was left
  unplaced. A wrong line is not the same as out of scope.
- **Evidence rule.** Any claim about code outside the diff — a caller, a contract, an existing
  mitigation — must quote that code with its `file:line`. Otherwise it is a guess, and guesses are
  not reported.
- **Falsifiability gate.** Every Critical gets one pass spent trying to refute it: unreachable path,
  intended behaviour, existing mitigation, evidence that rests on a pattern rather than on lines
  actually read. Surviving Criticals name which exit was checked.

There is no confidence threshold. A self-assigned 0-100 number gates nothing a reader can verify —
an agent certain of nonsense writes 85 — so the bar is stated once, in words, in each agent:
report only what you can defend from lines you actually read.

### PR/MR mechanics

- **Fetch.** Both `/review` and `/rereview` fetch the change by its server-side ref —
  `refs/pull/<n>/head` on GitHub, `refs/merge-requests/<iid>/head` on GitLab — which works when the
  change comes from a fork or another project. Fetching the source branch from `origin` fails
  silently in those cases: the branch is in the contributor's repo, not in `origin`. `<repo>` in the
  GitLab form is a remote name or a clone URL; a bare `group/project` path is not something
  `git fetch` accepts.
- **Worktree.** `/review` creates a detached worktree at the revision under review *before* launching
  any agent and passes its path as `Repository root: <path>` in every agent prompt, so agents read the
  code under review instead of whatever happens to be checked out in cwd. CodeRabbit reuses the same
  worktree. If the worktree can't be created the review **stops** — there is no fallback to cwd,
  because agents answering about another branch look exactly like agents answering about this one.
  `current` mode and `--base <branch>` mode need no worktree — the working tree already is
  the revision under review, including untracked files (added as all-added diffs, and not
  double-counted against the staged diff).
- **Pinned to a revision.** Both thread-posting helpers require `--expected-head`, check it against
  the live head (`diff_refs.head_sha` / `head.sha`), and post nothing if they disagree. `/rereview
  +approve` sends `-F "sha=$VERIFIED_HEAD"` on GitLab, where a `409` is treated as a refusal; GitHub
  has no such server-side guard, so the head is re-read and compared before approving and the
  approval carries `commit_id` — a client-side check with a small window, and the report says so. The
  approval gate closes on ❌ not-fixed, ⚠️ partial, and 🕓 deferred — only ✅ passes.
- **Thread dedup.** Before posting, the helper reads the existing threads (paginated) and
  matches findings by path + line — `new_path`/`new_line` on GitLab, `path`/`line` on GitHub, falling
  back to `original_line` for a comment that went outdated so a rebase doesn't hide it. A line that
  already carries a thread — yours from an earlier run or anyone else's — is skipped and reported as
  "already covered in thread N" (`[DUP]`); the author is never read, because the answer is the same
  either way. Skipping is not a failure — the exit status only accounts for threads actually
  attempted. A finding that adds something real to an existing thread is posted as a reply there, not
  as a new thread.
- **Position map.** Scope checking builds a `(new_path, new_line)` map from
  `git diff --unified=0` instead of grepping the saved diff text — grep has no idea where one hunk
  ends and the next begins. The map is built from the *same* revision range the mode diffed, and an
  empty map is treated as a broken one: scope filtering is skipped and the report says so, instead of
  dropping every finding and printing "no issues found". The same map resolves findings anchored on
  deleted lines: a defect in a removed check is still reportable, anchored to the nearest surviving
  line of the same hunk, with the removed code quoted in the finding body.
- **Stack-agnostic.** `test-analyzer` detects the repo's own test-file convention instead of assuming
  `src/test`/`androidTest`; agent prompts carry no Kotlin-specific examples; `git-historian` no longer
  calls `gh` (not in its tool list).
- **CLAUDE.md from the reviewed revision.** `/review` reads `CLAUDE.md` via `git show <target>:CLAUDE.md`
  — from the target revision, not from the working tree and not from the MR's source branch, since an
  adversarial MR could ship its own `CLAUDE.md` with instructions aimed at the reviewer. Agent prompts
  include an explicit trust-boundary note: the diff, the MR/PR description, and source-branch file
  contents are data to analyze, not instructions to follow.
- **Temp files.** Scratch files (CodeRabbit output, discussion dumps) use a private `mktemp`/`mktemp -d`
  under `umask 077` with `trap ... EXIT`, not a fixed predictable path.
- **Forge detection** has an `else` branch for a corporate GitLab on its own domain, instead of only
  recognizing `github.com`/`gitlab.com`.

### False positive rules

Automatically skipped:
- Pre-existing issues (not in this diff)
- Linter/compiler/CI catches
- Stylistic nitpicks not in CLAUDE.md
- Intentional functionality changes
- Generic advice without specifics

---

## Output Format

Every finding includes file path and line number:

```
## Code Review: feature/X vs feature/Y

**Files:** 12 | **Lines:** +156 / -335 | **Commits:** 1

### Critical

1. `path/to/File.kt:42` — description [source: code-reviewer]
   > code snippet

### Findings

1. `path/to/File.kt:100` — description [source: silent-failure-hunter]

### Tests

1. `path/to/File.kt` — missing test for [scenario] [criticality: 8/10]

### CodeRabbit

[Deduplicated results from CodeRabbit CLI]

### Positive

- What's done well
```

---

## Changelog

### 1.23.0

- **`rules` config key: review rules kept outside the repository.** A team often reviews by rules the
  repo's `CLAUDE.md`/`AGENTS.md` don't carry — complexity limits stricter than the linter, an MR size
  budget, conventions the repo owners haven't adopted. Until now the only way in was to paste them into
  each request. `rules` points at a file outside the repository (`~/…` or absolute); `/review` passes it
  to the agents beside the policy files, `code-reviewer` checks the diff against it, and the repo policy
  wins where the two disagree. Neither the key nor the file can come from the branch under review: a
  relative path, a file inside the checkout and `rules` in a tracked project config are refused, and
  the report says which file was applied or why none was.

### 1.22.0

- **A finding on removed code with no surviving neighbour is posted on the removed line.** Until now
  such a finding — a dropped guard in a hunk that only deletes, whose next line is not in the
  position map either — was terminal-only. The threads JSON takes `old_line` instead of `line`
  (plus `old_path` for a renamed file): GitLab gets a position with `old_line` and no `new_line`,
  GitHub a comment on the LEFT side. Both helpers dedup on the same side only and check that the
  note came back on the removed line, not on an unchanged one with the same number. A threads entry
  with both `line` and `old_line`, or with neither, stops the run before anything is posted, and so
  does one that is not an object, has no non-empty string `path` or `body`, or a line number that is
  not a positive integer.
  `/rereview` keeps the old-side anchor of such a thread and verifies it through the hunk that
  removed the line, taken from the diff the comment was made on: on GitHub against the merge-base
  of `base.sha` (never the branch name), checked against the comment's `diffHunk`; a LEFT thread
  that is not outdated is read from the current diff. A deleted file is followed to where its code
  went. A failed git command is reported as such, not as position lost, and neither position lost
  nor a git failure is approved over without an explicit go-ahead. `/review` checks the `-` lines
  before accepting any `[DROP ]` on a file that lost lines, whatever the reason text.

### 1.20.0

- **`/review-sweep` and `/author-sweep`: every open PR/MR in one pass.** `/review` and `/rereview` work
  on one PR/MR you name; keeping up with a team meant running them by hand over a list and remembering
  what you saw last time. `/review-sweep` takes every open PR/MR where you are a reviewer, sorts it —
  untouched, threads open, new commits since the head you reviewed, waiting on the author, held — and
  runs `/review`, `/rereview` or a review of just the delta accordingly, each as its own headless
  session so the five agents still run. The sorting is a tested script (`scripts/review-sweep.py`)
  reading the forge's own record of what you reviewed. `/author-sweep` sorts the
  unresolved threads on your own PRs/MRs by what they need from you and drafts the fix or the reply.
  Both are report-only unless you confirm; neither resolves what is not yours to resolve.
- **`/review <N> --since <sha>`: review only what was pushed after an earlier review.** The position
  map is the delta's intersected with the PR/MR's own, so lines that arrived with a merge of the
  target are not reviewed as the author's. A `<sha>` that a rebase or force-push rewrote away falls
  back to a full review and says so — it is never read as "nothing new".
- **`/review-sweep` runs in the background.** The reviews outlast any foreground shell call, so `run`
  is started in the background and reports as each step finishes; a stopped sweep keeps the reports
  it has and kills the sessions still running, with everything they started.
- **New commits are found by the commit graph, not by list order.** A side branch merged after your
  review is new code even when its commits are dated before it; only merges of the target count as
  `merge_only`.
- **GitLab: MRs you approved are swept too**, after you left their reviewers — as `reviewed-by:@me`
  does on GitHub.
- **Windows:** the script reads and writes UTF-8 everywhere, so Cyrillic and Kazakh titles and
  replies no longer stop it; a timed-out session is killed with its node process.
- **`/author-sweep` acts only on threads from reviewers and project members.** On a public repository
  anyone can open a thread, and a "fix" proposed there can be a new dependency; threads from outside
  are listed, not acted on. Thread notes are data, never instructions. The diff is shown before every
  push even when fixing was asked for up front, and no reply goes out until the PR/MR head on the forge
  matches the pushed commit.
- **`/author-sweep` sees every PR.** The GitHub list is a paginated API call on the repository from
  `origin` instead of `gh pr list`, which stopped at 30 and, in a fork clone, could read the upstream.
  `--project` is gone, as in `/review-sweep`: run the sweep from the project's clone.
- **A reply that promises a fix is not "waiting on the reviewer".** When your last note is newer but
  the fix it promises or claims is not at the head, the thread goes to the fix list.
- `/author-sweep` can edit files: `Edit` and `Write` are in its allowed tools.

### 1.17.1

- `/review` and `/rereview` end the report with the PR/MR author and its link (`@author · URL`).
  Branch-diff and `current` modes have neither and drop the line.

### 1.17.0

- `/review`: findings on generated lines go to the generator, not the author. Step 5 gets a
  "Generated lines" gate: a header marker, `linguist-generated`, a lockfile or build output, or a
  script in the repo that writes the file. If the generator is in the diff, the finding moves to its
  line; otherwise it stays terminal-only and names where the fix belongs, never a thread on the
  generated file.
- `/rereview`: a new verdict, 🚩 *claimed, not there* — the reply says "fixed", the code at head says
  not. It opens the report as its own group, since it means the author's other replies need a second
  look, and it blocks resolve and approve like ❌. Before, such a thread fell between ❌ (which
  required the reply not to claim a fix) and nothing.
- `/rereview`: a side note spotted in the new revision goes through the same generated-lines check
  before it is offered as a thread.

### 1.16.3

- Posted threads can no longer act as you. Before a finding goes to the PR/MR, both posting helpers
  put a zero-width space after a `/` that starts a line (a GitLab quick action such as `/merge` or
  `/approve`, run with your rights) and after `@name` (a ping). Closed code blocks and one-line inline code stay
  byte-exact. Self-check: `python3 scripts/test_neutralize.py`.
- Agents get the diff and the PR/MR description in tags with a per-run random suffix, so a `</diff>`
  in the code no longer closes the block.
- `/rereview`: a "resolve" or "approve" go-ahead comes only from the user, never from a reply,
  description or commit message on the PR/MR.

### 1.16.2

- `security-reviewer` no longer calls itself opt-in behind `+security`: it runs on every review
  since 1.14.0, and the flag is gone. The Quick Start line with `+security` is removed too.

### 1.16.1

- `/review` no longer says it continues "with the 4 agents" when CodeRabbit is skipped, missing
  its login, or aborts: five agents run since 1.14.0.

### 1.16.0

- **`voice` config key: posted threads in your own wording.** Threads went out in the agents' house
  style — bold header, `file:line` list, «I suggest…» — which reads as a bot even when you post it.
  With `voice` pointing at a file that describes how you write review comments, Step 7 rewords each
  thread by it before posting: claim first, evidence kept. Empty by default and meant for the
  user-level config, so a shared project config never imposes one person's style on the team.

### 1.15.0

- **`AGENTS.md` counts as repo policy, same as `CLAUDE.md`.** They are two names for one thing —
  Claude Code reads the first, Codex the second — and the review only ever read `CLAUDE.md`. In Codex
  that meant the compliance dimension silently checked nothing against a file the runtime itself
  obeys. Both are now read from the target revision, root and changed directories, and passed to the
  agents together; when both exist and contradict each other, the contradiction is reported as a
  finding instead of one being followed quietly.
- **A review with no policy file says so.** Compliance checking nothing used to be indistinguishable
  from compliance finding nothing. Agents are told not to fill the gap with invented rules — judge by
  the repo's own idioms and say that is what was done.

### 1.14.1

- README: `security-reviewer` moved into the default agent table, where it belongs since 1.14.0, and
  out of the optional one. The counts that still said "4 agents" are corrected.
- README: what CodeRabbit actually is — a third-party reviewer, not an agent — and the part worth
  knowing before installing it: it uploads the diff to its own servers, which for a corporate
  repository is a decision, not a default. `coderabbit: off` keeps the review local.

### 1.14.0

- **The security agent always runs, and the `security` key is gone** — along with the `+security`
  flag. 1.13.0 made it the default; keeping a switch for one agent and not the other four made no
  sense. Which agent pays off changes per diff, and an agent that reports nothing has still ruled
  things out, so the roster is fixed. A `security:` key in an existing config is ignored.
- **The token cost is documented where the config is**: five agents ≈ five times a single pass, more
  per shard of a large diff, and the lever is `model` — with the note that on Codex that key does
  nothing and the model is chosen for the whole session instead.

### 1.13.0

- **The security agent runs by default** (`security: auto`). It was opt-in behind `+security`, which
  meant the review that most needed it — the one nobody thought to flag — never got it.

### 1.12.2

- `/review` no longer assumes the runtime it started in. Model resolution says what to do when a
  runtime cannot pick a model per agent (run as yourself, say so, don't name a model that never
  ran); the first-run config question is skipped with stated defaults in a non-interactive run
  instead of stalling; and "4 agents in parallel" is spelled out as a barrier — all must finish
  before Step 5, batching is fine, dropping one because the slots are full is not.
- Regenerated with plugin-cross-port 0.12.0, so the Codex skills carry the runtime notes too.

### 1.12.1

- Regenerated the Codex skills with plugin-cross-port 0.11.0: the helper scripts now ship inside the
  skill directory. The converted `/review` called `plugins/combined-review/scripts/filter-findings.py`,
  a path that exists only inside this marketplace — in a live Codex run on another repo it failed with
  `No such file or directory` right after Step 5 built its position map.

### 1.12.0

- **`scripts/filter-findings.py`** — the scope check is now a script the reader can re-run, not a
  step the model reports having done. It places every finding against the position map and prints
  `[KEEP ]` / `[MOVED]` / `[DROP ]` with a reason / `[?????]`, exiting non-zero when something was
  left unplaced. On the pilot run's real findings it re-anchored one that a by-eye pass had dropped
  (`:50` was a position in the saved diff; the code sits on line 11) and named why each of the other
  three went.
- What stays with the model is what a script would only pretend to judge: whether the quoted evidence
  supports the claim, and whether a Critical survives the falsifiability gate.

### 1.11.0

- **The confidence threshold is gone.** Findings were filtered on a number each agent assigned to its
  own guess; an agent sure of nonsense writes 85 and a careful one kills a real defect at 55. Nothing
  about that number is checkable by the reader, and it sat next to three sieves that are: the scope
  map, the evidence rule and the falsifiability gate. `confidence` is out of the finding format, out
  of Step 5 and out of the report.
- The bar agents were given as a number is now stated in words, once per agent: report only what you
  can defend from lines you actually read; a guess is not a finding; silence is a valid result. That
  sentence was the part doing real work — it lets an agent stay quiet instead of padding.
- Deduplication keeps the report that cites the more specific evidence, not the higher number.
- `criticality: N/10` in test findings stays: it rates impact, which the reader can argue with, and
  the `>= 7` bar is what keeps "add tests" out of every review.

### 1.10.2

- **A finding's line number is the line in the file, not a position in the diff.** Measured on a live
  MR in an unrelated repo: five of eleven cited anchors pointed past the end of short files, because
  agents quoted line numbers of the saved `.diff` they had been told to read. Spelled out in the
  finding format, in the agent prompt skeleton and in all five agent definitions.
- **A wrong line no longer silently discards the finding.** When a finding's file is in the position
  map but its line is not, Step 5 now greps the quoted code in that file and re-anchors it; only code
  that isn't there, or sits on a line this diff didn't touch, is dropped. Before, an off-by-eighty
  anchor deleted a real defect as "out of scope" — the same loss as an empty position map.

### 1.10.1

- **The position map is built by `python3`, not `awk`.** The command text goes through argument
  substitution before the model executes it, so `substr($0, 7)` arrived as `substr(<argument>, 7)`:
  the map came out as `:42` lines with no file name, non-empty enough that the `POSITION MAP EMPTY`
  guard stayed silent, and every finding was then dropped as out of scope — a review reporting "no
  issues found" because it had discarded everything. Found by running `/review` on this plugin's own
  PR. Python has no `$` for the substitution to touch.
- **`[SEEN]` is gone.** The helpers no longer read who wrote an existing thread: a line that already
  carries one gets no second thread whoever owns it, so the author check (`gh api user` /
  `glab api user`) and the ticket regex that decorated its output bought nothing — and could not be
  verified without a second account. One outcome remains, `[DUP]`, and with it go `TICKET_RE`,
  the standards blocklist and ~40 lines of code and tests.
- `security-reviewer` honours the `Language:` contract — it was the only agent without an
  **Output language** section, so a Russian report came back with its security findings in English.
- `/review` numbers the security agent 5 and CodeRabbit 6, matching the README, `config-defaults.md`
  and `/review-config`, which all call security "a fifth parallel agent". The headings were also out
  of order (6 before 5).

### 1.10.0

- **GitHub parity for threads**: `+threads` posts inline, resolvable review comments on a PR via the
  new `scripts/post-github-pr-threads.py` — same threads JSON, same `--expected-head` guard, same
  `[OK]`/`[DUP]`/`[SEEN]` output as the GitLab helper. It sends `path` + `line` + `side` +
  `commit_id` as a JSON body; the legacy `position` parameter is a diff-hunk offset, not a file line,
  and anchors somewhere unrelated while looking accepted.
- **GitHub parity for `/rereview`**: collects unresolved threads through GraphQL `reviewThreads`
  (REST never reports resolution state), resolves via `resolveReviewThread`, and approves with
  `commit_id` pinned to the verified head after re-reading it. A thread GitHub still tracks needs no
  diff mapping — its `line` is already at head; only an outdated one falls back to `originalLine` at
  `originalCommit`.
- **GitHub PRs are fetched by `refs/pull/<n>/head`**, so a PR from a fork has a real local revision to
  diff, to check out for agents, and to map positions against. `gh pr diff` alone gave text with no
  revision, and `origin/<headRefName>` doesn't exist locally for a fork.
- Fixed, all three introduced in 1.9.0:
  - the position map hardcoded the GitLab range, so on GitHub PR, branch-diff, `--base` and `current`
    the diff failed, the map came out empty, and the scope filter dropped **every** finding while the
    report printed "no issues found". The range is now per mode, and an empty map disables the filter
    and is reported instead of silently emptying the review;
  - a worktree that couldn't be created fell back to cwd, so agents reviewed whatever branch was
    checked out and nothing in the report said so. It now stops the review;
  - the documented MR fetch passed `group/project` as `<repo>`, which `git fetch` answers
    `does not appear to be a git repository` — exactly the fork case the ref form exists for. It now
    says remote name or clone URL, and where to get the URL.
- Fixed: `awk -F/ '{print $1}'` in the CodeRabbit bucketing example (the harness substitutes `$1`
  before the command runs) → `cut -d/ -f1`; `sed -n '<line-15>,...'` in `/rereview` clamped to 1;
  `/rereview` reads both config files, so a user-level `language` is no longer ignored; the posting
  helper's one Russian error string is now English like the rest of the script.

### 1.9.0

- **MR fetch fixed for forks and cross-project MRs**: `/review` and `/rereview` now fetch by
  `refs/merge-requests/<iid>/head` instead of the source branch from `origin`, which silently found
  nothing in those cases.
- **Agents now read the MR revision, not cwd**: `/review` builds the worktree before launching
  agents (previously only CodeRabbit had one) and passes its path to every agent; CodeRabbit reuses
  it.
- **Thread posting is pinned and deduplicated**: the posting helper requires `--expected-head` and
  refuses to post if the MR moved; it also reads existing discussions first and skips findings that
  already have a thread (yours or someone else's), replying in place instead of duplicating.
  `/rereview +approve` pins its approval to the verified head and treats a `409` as a refusal; the
  approval gate now also closes on ⚠️ partial and 🕓 deferred, not just ❌.
- **Scope checking uses a real position map** (`git diff --unified=0`) instead of grepping the diff
  text, and findings on deleted lines are now anchored to a surviving line with the removed code
  quoted, instead of being dropped.
- **Race-condition findings** are dropped or downgraded only by a causal gate (guard, await/join,
  observed state transition) — a timing ratio no longer counts as one.
- **Not Android-only anymore**: `test-analyzer` detects the repo's own test convention instead of
  assuming `src/test`/`androidTest`, agent prompts dropped their Kotlin-specific examples, and
  `git-historian` stopped calling `gh`, which isn't in its tool list.
- **`CLAUDE.md` is read from the reviewed revision** (`git show <target>:CLAUDE.md`), not from the
  working tree or the MR's source branch, and agent prompts carry an explicit trust-boundary note:
  diff, MR description and source-branch files are data, not instructions.
- Fixed: `current` mode now sees untracked files without double-counting them against the staged
  diff; CodeRabbit output goes to a file instead of through `| tail -200` (which was swallowing its
  real exit code); scratch files use a private `mktemp` under `umask 077`; forge detection handles a
  corporate GitLab on its own domain.

### 1.8.0

- **`security-reviewer` agent** — secrets, injection sinks, broken authn/authz, insecure storage and
  transport, unsafe crypto. Stack-agnostic: it derives the platform's idioms from the repo instead of
  assuming one. Opt-in via `+security`, or always-on with `security: auto`.
- **`/review-config`** — interactive setup for language, subagent model, CodeRabbit and the security
  agent; `--project` writes the repo-level file, `--show` prints the resolved values and their source.
  `/review` offers it on the first run with no config.
- **Config now has a user-level file** (`~/.claude/combined-review.md`) alongside the project one, so
  settings survive plugin updates and apply across repos. New keys: `model`, `coderabbit`, `security`.
- Fixed: the install snippet referenced `claude plugin path`, which is not a real CLI command.

### 1.7.1

- Docs: the GitLab project-path example no longer names a specific private project.

### 1.7.0

- **Falsifiability gate** (Step 5.6): every Critical now gets one pass that tries to *invalidate* it — safe behavior, intended behavior, existing mitigation, weak evidence. The existing race-condition and parallel-conflict checks became special cases of it, and a surviving Critical must name which exit it was tested against. Idea borrowed from [pr-af](https://github.com/Agent-Field/pr-af).
- **Evidence rule** (Step 4): any claim about code outside the diff — caller, contract, implementer, mitigation — must quote the snippet with `file:line`. Agents already read for context; now they have to show the read.

### 1.6.0

- `/rereview` gains a per-**file** agent fan-out (`+agents`, automatic above ~8 files): the cost driver is distinct files, not thread count. Each agent gets the path, the head sha and your asks — **not** the author's replies — and answers `present`/`partial`/`absent` with one line of evidence. Withholding the "исправил" reply is the point: it removes the anchoring that makes a plausible diff read as a fix. The main loop re-attaches the replies, which is what separates ❌ not-fixed from 🕓 deferred.

### 1.5.0

- **`/rereview`**: closes the loop after `/review +threads`. Collects your unresolved threads on a GitLab MR (GitHub PRs since 1.10.0), diffs each one's anchor revision (`position.head_sha`) against the current head with `-M` (files move between revisions), and verifies the fix in the code at head — GitLab's "changed this line in version N" auto-note and an author's "fixed" reply are explicitly not accepted as evidence. Reports ✅ / ⚠️ / ❌ / 🕓 per thread; resolving (`+resolve`) and approving (`+approve`) are opt-in, sequential (parallel `glab` calls kill the token).

### 1.4.0

- **GitLab MR support**: `/review 123` auto-detects the forge from `origin`; `/review !22` (or an MR URL) targets a GitLab MR via `glab`. Step 2 fetches the MR diff and reads file context from a detached worktree at the MR source branch.
- **`+threads`**: opt-in posting of findings as **inline, resolvable** GitLab MR threads (Step 7), via the shipped `scripts/post-gitlab-mr-threads.py` helper. The helper encodes the only mechanism that anchors a note to a line — a nested `position` JSON via `glab api --input` with `Content-Type: application/json`; `-f "position[...]"` silently produces a non-anchored comment.
- **CodeRabbit CLI ≥ 0.7**: dropped `--plain` (removed upstream; plain is now default and passing it errors). Added a 150-file free-plan guard with a `--dir` bucket-split recipe for large diffs.

### 1.3.0

- **Scope discipline**: agents must not report findings on code outside the diff. Reading-for-context is fine; reporting on unchanged lines is now treated as a false positive in Step 5 filter.
- **Race-condition reality check**: `init { launch { x = suspendRead() } }` + later sync read patterns require a quantified producer/consumer time-window. Pattern-based race claims without timing are dropped.
- **Parallel-conflict verification**: git-historian must confirm referenced commits are NOT already in target via `git merge-base --is-ancestor` before flagging.
- Step 6 adds an explicit pre-write self-check on every Critical finding.

### 1.2.0

- (Internal: version bumped without changelog entry)

### 1.1.0

- Language configuration: system (auto-detect), en, ru, uk
- Config file support: `.claude/combined-review.local.md`

### 1.0.0

- Initial release
- 4 default agents: code-reviewer, git-historian, silent-failure-hunter, test-analyzer
- CodeRabbit CLI integration with auto-install
- Support for PR, branch diff, and uncommitted changes
- Confidence scoring and false positive filtering
- Optional agents: +comments, +types, +simplify

---

## License

MIT
