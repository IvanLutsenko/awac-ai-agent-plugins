#!/usr/bin/env bash
# Runs the PreToolUse guard over sample commands. Nothing is pushed: the guard only
# reads the JSON on its stdin.
#
#   bash tests/test-guard.sh               the snippet from README.md
#   bash tests/test-guard.sh path/to/guard a guard of your own (exit 2 or a "deny" JSON)
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
TMP="$(mktemp -d)"
trap 'rm -r "$TMP"' EXIT
export HOME="$TMP" # the guard takes marks from ~/.claude/push-gate
mkdir -p "$TMP/.claude/push-gate"

GUARD="${1:-}"
if [ -z "$GUARD" ]; then
  GUARD="$TMP/guard.sh"
  awk '/^```bash$/ { b = ""; on = 1; next } /^```$/ { if (on && b ~ /PUSH_RE/) printf "%s", b; on = 0 } on { b = b $0 "\n" }' \
    "$HERE/../README.md" > "$GUARD"
  [ -s "$GUARD" ] || { echo "no guard snippet in README.md"; exit 1; }
fi

failed=0
n=0
check() { # $1 expected deny|pass, $2 command, $3 tool_use_id
  local out rc got
  out=$(jq -n --arg c "$2" --arg i "${3:-no_such_id}" '{tool_name: "Bash", tool_input: {command: $c}, tool_use_id: $i}' | bash "$GUARD" 2>/dev/null)
  rc=$?
  got="exit $rc"
  if [ $rc -eq 2 ] || { [ $rc -eq 0 ] && printf '%s' "$out" | grep -qE '"permissionDecision"[[:space:]]*:[[:space:]]*"deny"'; }; then got=deny
  elif [ $rc -eq 0 ]; then got=pass; fi
  n=$((n + 1))
  [ "$got" = "$1" ] || { failed=$((failed + 1)); printf 'FAIL want %s, got %s: %s\n' "$1" "$got" "$2"; }
}

while IFS= read -r c; do check deny "$c"; done <<'EOF'
git push
git push origin x
git push>/dev/null
git push>log 2>&1
git push 2>&1
git push</dev/null
echo `git push`
git -C /a/b push
git -C "/a b" push
git -C $(git rev-parse --show-toplevel) push
git -C "$(git rev-parse --show-toplevel)" push
git -C $(git rev-parse --show-toplevel)/sub push
git --git-dir=$(git rev-parse --git-dir) push
git -P -c http.x=y --no-pager push
git subtree push --prefix x origin b
git -C /a subtree --prefix x push origin b
gh repo create x --source=. --push
gh repo create x --source=. "--push"
gh repo new x --source=. --push
git -c user.name="A B" push
git -C "$(dirname "$0")" push
git -C "$(cd "$D" && pwd)" push
git -C `git rev-parse --show-toplevel` push
git -C /a\ b push
git -C "$R"/sub push
git subtree --prefix="a b" push origin b
git -c "alias.p=push" p
git push\
git -c user.name="O\"Neil" push
git -c core.sshCommand="ssh -i \"$KEY\"" push
git -c user.name=$'O\'Neil' push
git -c user.name="A; B" -c alias.p=push p
git --config-env alias.p=P p
git --config-env a.b=HOME push
git --attr-source HEAD push
git -C -my.repo push
git subtree -m "a b" push --prefix x origin b
gh repo create x -d "a & b" --source=. --push
bash -c "git -c user.name=\"A B\" push"
bash -c "git -C \"/a b\" push origin x"
bash -c "git -C \$(pwd) push origin main"
ssh host "git -c user.name=\$(whoami) push"
bash -c "git -C \`git rev-parse --show-toplevel\` push"
bash -c "git -c x=\$(pwd) -c alias.p=push p"
bash -c "git push"
( git push )
/usr/bin/git push
git status; git push origin x
git -c alias.p=push p
EOF
check deny $'git status\ngit push'
check deny $'git -C /a \\\n  push'
check deny "git push$(printf '\necho filler%.0s' {1..8000})" # an early match in a long command
check pass "git log$(printf '\necho filler%.0s' {1..8000})"

while IFS= read -r c; do check pass "$c"; done <<'EOF'
git status
git pushx
npm push
git log --grep push
git commit -m "push fix"
git -C /a log -- core/push/push-impl
git-push-helper
git log | grep -c push
git stash list
git subtree pull --prefix x origin b
git subtree pull --prefix x origin b -m "fix push"
git subtree split --prefix x -b push
git -c user.name="A B" log --grep push
gh repo create x --private
git -P log push
git -P grep push
git -C /a; push
git --config-env a.b=HOME log push
git -c user.name="O\"Neil" log --grep push
bash -c "git -C \"/a b\" log --grep push"
bash -c "git -C \$(pwd) log --grep push"
gh repo view x
git -C $(git rev-parse --show-toplevel) status
git -C $(git rev-parse --show-toplevel) log -- core/push/x
R=/tmp/r; git -C $R merge-base --is-ancestor origin/feature/x origin/release; grep -rn 'Push(' $R/core/push --include=*.kt
ls -la
EOF

# The README snippet refuses what it cannot read.
if [ -z "${1:-}" ]; then
  n=$((n + 1))
  printf 'not json' | bash "$GUARD" >/dev/null 2>&1
  [ $? -eq 2 ] || { failed=$((failed + 1)); echo 'FAIL want deny on unreadable input'; }
fi

# The mod's mark lets its own call through, once.
touch "$TMP/.claude/push-gate/toolu_1"
check pass 'git push' toolu_1
check deny 'git push' toolu_1

[ $failed -eq 0 ] && echo "All $n guard cases passed." || { echo "$failed of $n guard cases failed."; exit 1; }
