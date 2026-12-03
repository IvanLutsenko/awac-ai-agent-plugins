---
name: combined-review-review-config
description: Set up combined-review: language, subagent model, CodeRabbit, second vendor, voice, reviewer rules. Writes a config that survives plugin updates. Use when the user invokes /review-config.
version: 0.1.0
---

> Converted from Claude Code command `/review-config`.
> Review and adapt: hooks and MCP tool IDs may need manual mapping for Codex.

# Combined Review — config

## Where the config lives

Two files, neither inside the plugin — a plugin update or reinstall never touches them:

- **User-level (default):** `~/.claude/combined-review.md` — applies in every repo.
- **Project-level:** `.claude/combined-review.local.md` in the repo root — overrides the user file
  key by key. Add it to `.gitignore` unless the team wants a shared setting.

Resolution order for each key: project file → user file → built-in default. Missing file is not an
error; missing key falls through to the next level.

## Arguments

**$ARGUMENTS**

- no arguments → interactive setup, writes the user-level file
- `--project` → interactive setup, writes the project-level file
- `--show` → print the resolved config with the source of each value, change nothing

## Step 1 — Read what is already there

```bash
cat ~/.claude/combined-review.md 2>/dev/null
cat .claude/combined-review.local.md 2>/dev/null
which coderabbit >/dev/null 2>&1 && coderabbit auth status 2>&1 | head -5
which codex claude
```

With `--show`: print each key, its effective value, and where it came from (project / user / default).
Stop here.

## Step 2 — Ask (one question per key, current value as the default)

1. **Report language** — `system` (detect from CLAUDE.md or locale), `en`, `ru`, `uk`.
2. **Subagent model** — `sonnet` (default), `opus` (deeper, burns the plan faster), `haiku` (cheap,
   shallow), `inherit` (whatever the session runs on). This is what the review agents run on; the
   plugin keeps its own per-agent tuning underneath.
3. **CodeRabbit** — `auto` (use it when the CLI is installed and authenticated), `off`.
   If the CLI is missing: `npm i -g coderabbitai` or see coderabbit.ai/cli. If it is installed but
   `coderabbit auth status` says unauthenticated: `coderabbit auth login`. The plugin stores no
   CodeRabbit credentials — the CLI keeps its own.
4. **Second vendor** — `off` (default) or `auto`: one extra pass by the other vendor's CLI — `codex`
   when the review runs in Claude Code, `claude` when it runs in Codex. Say plainly before they pick
   `auto`: the diff and the PR/MR description go to that vendor under the user's own subscription and
   spend its limits; check that the code is allowed to go there. From Codex the call needs approval
   to leave the sandbox on every run; do not suggest a `prefix_rule` for `claude -p` — it would match
   any flags after it.
   With `auto`, also ask about `vendor_model` and `vendor_effort`. Leave them empty to use the vendor
   CLI's own config. Set them to make the review cheaper than the user's everyday setting, for example
   `gpt-6.2-sol` and `medium` for Codex. One pass over one diff does not need the most capable model
   at high effort. That combination is the fastest way to use up the vendor's plan.
5. **Voice for posted threads** — empty (default: threads carry the agents' wording) or a path to a
   file describing how the user writes review comments, e.g. `~/.claude/skills/my-voice/SKILL.md`.
   Only `+threads` uses it. Personal by nature — put it in the user-level file, not a shared project one.
6. **Reviewer rules** — empty (default) or a path to a file of review rules kept outside the repo:
   limits stricter than the linter, conventions the repo policy doesn't carry. `~/…` or absolute, and
   outside the repository (`git rev-parse --show-toplevel`) — `/review` refuses a relative path or a file
   inside the checkout. Per-project rules can go to `--project`, but only while that file is untracked
   (`git ls-files --error-unmatch .claude/combined-review.local.md` fails): `/review` ignores `rules`
   from a tracked project file. If it is tracked, say so and offer the user-level file instead. The
   repo's own `CLAUDE.md`/`AGENTS.md` win where the two disagree.

The agents themselves have no setting: all five run on every review. If the user asks to switch one
off, say that the roster is fixed on purpose — which agent pays off changes per diff — and that
`model` is the lever for cost.

Accept the defaults without ceremony if the user says so — the answer to all six can be «defaults».

## Step 3 — Write

Before writing a `voice` or `rules` path, check that it exists with `ls`; if it doesn't, say so and
ask again rather than writing a path every review would then reject.

Create the directory if needed, then write the file with only the keys the user chose — the template
shows every key; drop the ones left at their default:

```markdown
---
language: system
model: sonnet
coderabbit: auto
second_vendor: auto
vendor_model: gpt-6.2-sol
vendor_effort: medium
voice: ~/.claude/skills/my-voice/SKILL.md
rules: ~/.config/review-rules/my-team.md
---

# Combined Review config

Written by /review-config. Keys: language (system|en|ru|uk), model (sonnet|opus|haiku|inherit),
coderabbit (auto|off), second_vendor (off|auto), vendor_model (empty|model id), vendor_effort
(empty|low|medium|high), voice (empty|path to a style file), rules (empty|path to a rules file).
Project-level overrides live in
`.claude/combined-review.local.md`.
```

Report the path written and the effective values. Tell the user `/review-config --show` prints the
resolution, and that `/review` reads the file on every run — no restart needed.

## Codex differences

- A non-interactive run (`codex exec`, CI) has nobody to answer a prompt: continue on defaults, honour whatever the invoking prompt already specified, and report which defaults were used. If the whole point of the command is to ask, say that it needs an interactive session and stop rather than inventing answers.
