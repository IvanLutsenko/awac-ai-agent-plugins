---
# Combined Review — default config
# Run /review-config to write this interactively, or copy it yourself:
#   ~/.claude/combined-review.md            — user-level, applies in every repo
#   .claude/combined-review.local.md        — project-level, overrides the user file key by key (not tracker keys, feedback, status)
language: system
model: sonnet
coderabbit: auto
second_vendor: off
vendor_model:
vendor_effort:
voice:
feedback: off
status: off
localization: on
accessibility: off
rules:
tracker:
jira_host:
jira_auth: bearer
jira_user:
token_env: JIRA_PAT
token_command:
key_pattern: '[A-Z][A-Z0-9]+-\d+'
key_sources: [branch, title, commits]
parent_fields: [parent]
parent_depth: 2
ticket_fields: [description]
comments: false
---

# Combined Review config

Neither config file lives inside the plugin, so updating or reinstalling the plugin never touches
your settings. `/review` resolves every key separately: project file → user file → the defaults
above — except `feedback`, `status` and the Ticket alignment keys below, which come from the user file only. A missing file is not an error; a missing key falls through.

`/review-config` writes the user-level file, `/review-config --project` the project-level one, and
`/review-config --show` prints the resolved values with the source of each.

## Keys

**`language`** — language of the final report. `system` (default) detects it from the repo's
CLAUDE.md or your locale; `en`, `ru`, `uk` set it outright. Agents get the resolved language up
front and return their findings already in it; nothing is translated afterwards.

**`model`** — model the review subagents run on. `sonnet` (default) is the balance point; `opus` goes
deeper and burns a personal plan faster; `haiku` is cheap and shallow; `inherit` leaves each agent on
the model it declares. Per-agent tuning stays inside the plugin — this key moves all of them at once.

**`coderabbit`** — `auto` (default) runs CodeRabbit when its CLI is installed and authenticated, and
silently skips it otherwise; `off` disables the check entirely, so no install prompt and no CodeRabbit
section in the report. The plugin stores no CodeRabbit credentials: `coderabbit auth login` keeps its
own, and `coderabbit auth status` shows them.

**`second_vendor`** — `off` (default) or `auto`: one more pass by the other vendor's CLI — `codex exec`
when `/review` runs in Claude Code, `claude -p` when it runs in Codex. It bills that vendor's
subscription of whoever runs the review, and the diff goes to that vendor; `off` by default for that
reason. A missing CLI, a timeout or a quota error makes it `unavailable` in the report, never a failed
review.

**`vendor_model`**, **`vendor_effort`** — empty (default) or a model id and a reasoning level (`[a-z]+`, e.g. `low` … `xhigh`, `max`, Codex `ultra`) for
the second-vendor pass: `codex exec -m … -c model_reasoning_effort=…`, `claude -p --model … --effort …`.
When empty, the vendor CLI uses its own config. The plugin forces no effort. Use these keys to make
the review pass cheaper than your everyday model, for example `gpt-6.2-sol` and `medium`.

**`voice`** — empty (default) or a path to a file describing how you write review comments. Only
`+threads` reads it: before posting, each thread is reworded by that file — claim first in your words,
then the evidence. What gets found and the terminal report stay as they are. It is personal, so keep it
in the user-level file.

**`feedback`** — `on` or `off`; `feedback` default: `off`. With `on`, every thread `+threads` posts ends with one visible line
asking the reader to rate the finding with 👍 or 👎. The threads go out under your own account, so the choice
is yours: the key is read from the user-level file only, never from a project file, which can
come from the branch under review. `/review-stats` counts reactions and resolved threads with either value: the hidden
marker it finds threads by is always written.

**`status`** — `off` (default) or `on`. With `on`, `/review` and `/rereview` on a PR/MR finish by setting
your review status from what is on the forge: one or more open threads of yours → request changes;
none, no finding left in the report, and a complete review → approve, pinned to the commit that was
reviewed. Anything in between — findings that were not posted, an agent that failed, a thread of yours
that someone else resolved, in `/rereview` threads fixed but not yet resolved — sets nothing and says
why. A script takes the decision (`scripts/set-review-status.py`), from the forge's own record. It
never runs on your own PR/MR, on one you do not review, or inside `/review-sweep`; `-status` skips it
for one run. Request changes blocks the merge where the forge is set up that way. An approve says
that nothing of yours is open and that what this run read is clean, no more. Its limits: it does not know whether an
earlier review of the same head was complete; a request changes you set by hand is lifted once you
have threads and all of them are resolved by you, so leave a thread open for a block you mean to
keep; an approval of yours standing on the current head is taken back only for a thread newer than it; drafts
get no status; on GitHub the head pin is a check before the write, not a server guard, and a PR you
left threads on counts as one you review. The script itself refuses to write unless this key is `on`
in the user-level file. The key is read
from the user-level file only, never from a project file, which can come from the branch under review.

**`localization`** — `on` (default) or `off`. With `on`, `code-reviewer` also checks the user-visible text
the diff changes: a string added for one locale and missing for another, a hardcoded string where the
project keeps strings in resources, a sentence glued from pieces, placeholders that differ between
locales. It costs nothing on a diff with no such text. Switch it `off` where translations arrive
separately.

**`accessibility`** — `off` (default) or `on`. With `on`, `code-reviewer` also checks the UI the diff
changes: a control or image without a text alternative, a clickable element with no role or focus, a
touch target below the platform minimum, text that ignores the user's font scale.

**`rules`** — empty (default) or a path to a file of review rules kept outside the repository: limits
stricter than the linter, conventions a team follows that the repo's `CLAUDE.md`/`AGENTS.md` do not
(yet) carry. The path is `~/…` or absolute and must lie outside the repository — a relative path or a
file inside the checkout is refused, because the branch under review could rewrite it. `/review` takes
the key from the user-level file, or from the project-level file only while git does not track it.
`code-reviewer` checks the diff against the file and every agent cites it as reviewer rules; where the
two disagree, the repo policy wins and the report says so. The report also names the file used, or why
it was not applied.

**There is no key for the agents.** `localization` and `accessibility` switch check classes inside one
agent, not agents. All five run on every review, security included — which agent
turns out to be the useful one changes per diff, and one that reports nothing has still ruled things
out. Five agents cost roughly five times the tokens of a single pass; the lever for that is `model`,
not a shorter roster. A `security:` key left over from an older config is ignored.

## Ticket alignment keys

`/review-config tracker` writes these from a live ticket. No company host or field id ships in the plugin.

**Trust rule.** Every key in this section is read from the user-level file only; the same keys in a
project file are ignored with a note. A project file can be tracked in the branch under review, and
honouring it would let a PR send your token to its own host, run its own `token_command`, pick which
fields and comments your token fetches, or switch the check off. The ticket key comes from the branch, title
or commits by design; the token fetches only tickets you can already read. The token itself is never written to a config file.

**`tracker`** — empty (default: not set up; the report says so once a key is found), `off`, or `jira`.

**`jira_host`**, **`jira_auth`**, **`jira_user`** — the host (e.g. `example.atlassian.net`) and how to
sign in: `bearer` (default; a Data Center personal access token) or `basic` (Cloud; `jira_user` is the
email, the token is an API token).

**`token_env`**, **`token_command`** — where the token comes from: the env var (default `JIRA_PAT`), or a
command that prints it, run without a shell with a 10 s limit. `token_command` wins when both are set.

**`key_pattern`**, **`key_sources`** — regex for a ticket key (default: `ABC-123` style, optionally with a
named group `key`) and where to look, in order: `branch`, `title`, `commits`. The first source with a
match wins, at most three keys (a note says when more were found). With `tracker: jira`, when no key
from that source exists in Jira (`UTF-8` in a title, say), the next source is tried. Quote a pattern
in single quotes; a comment may follow the closing quote.

**`parent_fields`**, **`parent_depth`** — which issue-valued fields lead to the parent ticket (the first
that holds a key, per level; default `parent`) and how many levels to climb (default 2).

**`ticket_fields`**, **`comments`** — text fields read from each ticket (default `description`; custom
ones as `customfield_NNNNN`) and whether to add its comments (default `false`).
