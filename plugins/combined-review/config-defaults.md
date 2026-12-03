---
# Combined Review — default config
# Run /review-config to write this interactively, or copy it yourself:
#   ~/.claude/combined-review.md            — user-level, applies in every repo
#   .claude/combined-review.local.md        — project-level, overrides the user file key by key
language: system
model: sonnet
coderabbit: auto
second_vendor: off
vendor_model:
vendor_effort:
voice:
rules:
---

# Combined Review config

Neither config file lives inside the plugin, so updating or reinstalling the plugin never touches
your settings. `/review` resolves every key separately: project file → user file → the defaults
above. A missing file is not an error; a missing key falls through.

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

**`rules`** — empty (default) or a path to a file of review rules kept outside the repository: limits
stricter than the linter, conventions a team follows that the repo's `CLAUDE.md`/`AGENTS.md` do not
(yet) carry. The path is `~/…` or absolute and must lie outside the repository — a relative path or a
file inside the checkout is refused, because the branch under review could rewrite it. `/review` takes
the key from the user-level file, or from the project-level file only while git does not track it.
`code-reviewer` checks the diff against the file and every agent cites it as reviewer rules; where the
two disagree, the repo policy wins and the report says so. The report also names the file used, or why
it was not applied.

**There is no key for the agents.** All five run on every review, security included — which agent
turns out to be the useful one changes per diff, and one that reports nothing has still ruled things
out. Five agents cost roughly five times the tokens of a single pass; the lever for that is `model`,
not a shorter roster. A `security:` key left over from an older config is ignored.
