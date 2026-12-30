# push-gate

Asks before every `git push` the model runs. The question is Claude Code's own AskUserQuestion dialog: the full command, the repository, the branch and its upstream, how many commits go, and a warning for a force push, a push that deletes branches (`--delete`, `--mirror`, `--prune`, `:branch`) or a protected branch (`release`, `release/…`, `master`, `main`). A click on «Пушить» lets that one call run. «Отмена», a typed answer, Esc or a session with no one to ask (`claude -p`) refuse it, and the model reads why.

Version: 0.3.1

## What's New in 0.3.1

- Asks about pushes it used to miss: `git push>log`, `git -C $(…) push`, option values with spaces or escaped quotes (`git -c user.name="A B" push`), `git --config-env … push`, `git subtree push`, `gh repo create --push`, `gh pr new`, `codex --yolo`, and `glab mr create --push` or `claude --dangerously-…` after a description or a prompt of several lines.
- The dialog warns about a push that deletes branches and reads every push of the line, not only the first. `gh pr create -f` is no longer a force push, and `feature/main-screen` no longer a protected branch. It reads `--git-dir`, and with a `cd` before the push it warns that the repository and the branch may be others: it does not follow the `cd` and shows the session's own. When the mod cannot tell where the push runs (`git -C $(…)`), the dialog says so instead of "no upstream".
- The guard below changed, update yours. The old snippet called a `deny` function it never defined, exited with 127 and let every push through. If yours sets `pipefail`, mind the comment above its `grep`: a push at the start of a very long command got past.

## What's New in 0.3.0

- Pushes work again on Claude Code 2.1.340. The mod no longer runs the confirmed command: the engine now refuses `$.process.run` of a Bash call that is not allowed, and it passes `tool.check` and `classic.PreToolUse` past user mods, so a mod cannot lift a settings hook's deny. Instead, on the click the mod leaves the call's `tool_use_id` in `~/.claude/push-gate/`, lets the call run as the Bash tool's own, and the PreToolUse guard lets through only a push whose id is there, removing it.
- The guard below changed: update yours, or every push stays denied.
- A failure now says why: the refusal carries the hook's error.

## What's New in 0.2.0

- A confirmed command now runs from the mod itself, and its output reaches the model as the Bash call's result. Lifting a PreToolUse deny in `tool.check` stopped working in Claude Code 2.1.308: a managed-tier hook there hands the event past the user tier, so the click was asked for and then the push was denied anyway.
- The command runs under `bash -c` in the session's working directory, not in the Bash tool's shell: a `cd` from an earlier Bash call does not carry over, so give the repository with `git -C <path>`. Ten minutes at most.

## What's New in 0.1.1

- A push is `push` as git's subcommand, not the word anywhere in the line: a path like `core/push/…`, a `grep` pattern or a commit message no longer opens the dialog.
- The force and protected-branch warnings read only the push's own arguments: `merge-base origin/release` next to it is not a protected push.
- The repository line expands `-C "$R"` from an `R=…` earlier in the same command and takes the `-C` of the push itself, not of the first `git`.
- An inline alias (`git -c alias.p=push p`) still asks.

## What's New in 0.1.0

- The first release.

## Installation

```bash
/plugin install push-gate --marketplace IvanLutsenko/awac-ai-agent-plugins
```

**Requires** Claude Code with function hooks (mods), 2.1.308 or later. This is early access: the hook API can change between releases.

## What it asks about

- Any Bash command where `git`, then its global options (`-C <path>`, `-c <k=v>`, `--git-dir=…`, `--no-pager`), then `push` stand in a row. It catches `bash -c "git push"`, `( git push )`, `/usr/bin/git push`, `env git push`, option values with spaces or escaped quotes in quotes, `$(…)` or backticks (`-C "$(pwd)"`, `-c user.name="A B"`), the same escaped inside `bash -c "…"` (`\"`, `\$(…)`), a push on the second line, after a backslash-newline or right before a redirect (`git push>log`), `git subtree push`, and a git alias set inline with `-c alias.…` or `--config-env alias.…`. The word `push` in a path, a `grep` pattern or a commit message does not count.
- `glab … --push`, `gh pr create` and `gh repo create … --push` (`new` is the same command), which push on their own.
- `claude`, `codex` or `pi` started with their guards off (`--safe-mode`, `--bare`, `--yolo`, `--dangerously-…`).
- A command over 2000 characters is refused outright: the dialog shows every command whole, so nothing can hide past its end.

## Pairing with a PreToolUse guard

Alone, the mod refuses every push the person did not confirm. It is not a wall, though: a push from a script file, an interpreter (`python3 -c`), a git hook, an API call or another agent never passes through it. The guard below catches a plain `git push` the mod missed, for example when mods are off (`--safe-mode`): it denies every push in a PreToolUse hook in `settings.json`, except the one call the mod confirmed:

```bash
IN=$(cat)
CMD=$(printf '%s' "$IN" | jq -r '.tool_input.command // empty') || { echo 'push guard: jq could not read the command.' >&2; exit 2; }
# Same rule as GIT_PUSH in hooks/register.ts; keep the two in step.
# VAL: an option's value, one shell word; opts: options before the subcommand, the listed ones take a value.
read -r VAL <<'RE'
(\$?"(\\.|[^"\\])*"|\$'(\\.|[^'\\])*'|'[^']*'|`[^`]*`|\$\(([^()]|\([^()]*\))*\)|\\.|[^[:space:]"'`\\$;&|<>()]|\$[^[:space:]"'`\\;&|<>()])+
RE
opts() { printf '([[:space:]]+(%s)[[:space:]]+%s|[[:space:]]+-(%s)?)*' "$1" "$VAL" "$VAL"; }
GLOBAL=$(opts '-C|-c|--git-dir|--work-tree|--namespace|--config-env|--attr-source')
SUBTREE=$(opts '-P|--prefix|-b|--branch|-m|--message|--annotate|--onto')
read -r END <<'RE'
["']?push([[:space:];&|)"'<>`]|$)
RE
read -r ALIAS <<'RE'
(-c[[:space:]]+|--config-env[[:space:]=]+)["']?alias\.
RE
read -r GH <<'RE'
(^|[^[:alnum:]_.-])gh[[:space:]]+repo[[:space:]]+(create|new)[[:space:]](.*[[:space:]"'])?--push([^[:alnum:]_-]|$)
RE
PUSH_RE="(^|[^[:alnum:]_.-])git$GLOBAL[[:space:]]+((subtree$SUBTREE[[:space:]]+)?$END|$ALIAS)|$GH"
# sed gives each line twice, the second time without the \ of bash -c "git -C \"/a b\" push", \$(…) and \`…\`.
# Not a pipe into grep -q: it stops at the first match, and under pipefail a long command would pass.
grep -qE "$PUSH_RE" <<<"$(printf '%s\n' "$CMD" | awk '{ if (sub(/\\$/, "")) printf "%s ", $0; else print }' | sed 'p;s/\\\(["$`]\)/\1/g')"
if [ $? -ne 1 ]; then # 1: no push here; 0: a push; 2: grep could not tell
  # The mod's mark for this very call: used once.
  ID=$(printf '%s' "$IN" | jq -r '.tool_use_id // empty')
  case "$ID" in *[!A-Za-z0-9_-]*|'') ;; *) rm "$HOME/.claude/push-gate/$ID" 2>/dev/null && exit 0 ;; esac
  echo 'Push only through the push-gate dialog.' >&2 # the model reads stderr
  exit 2                                              # 2 denies the call; any other code lets it run
fi
```

`bash tests/test-guard.sh` runs this snippet over sample commands, `bash tests/test-guard.sh <file>` runs your own guard. Nothing is pushed.

A guard with a coarser rule than the mod's denies pushes the mod never asks about; a finer one lets them through unasked.

The click is the decision while the mod is loaded: every push it sees meets the dialog first, whatever marks exist. The mark only tells the guard which call was confirmed, and it is not a secret: a model that can run Bash can read a later call's id from the transcript and plant its mark. Without the mod, that gets a plain `git push` past the guard. That is no new hole, since an interpreter gets past any command-line guard anyway.

The server is the real boundary: protect the branches that matter (no force push, no deletion) on GitHub or GitLab.

## Tests

```bash
claude plugin test plugins/push-gate
bash plugins/push-gate/tests/test-guard.sh
```
