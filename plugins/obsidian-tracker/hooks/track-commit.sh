#!/bin/bash
# PostToolUse:Bash — capture git commit hashes to tracking
# Only activates for git commit commands, ignores everything else

INPUT=$(cat)
CWD=$(echo "$INPUT" | jq -r '.cwd // "."')

TRACKING_FILE="${CWD}/.claude/obsidian-tracking.json"

# No tracking → skip
if [ ! -f "$TRACKING_FILE" ]; then
  echo '{}'
  exit 0
fi

# Check if the bash command was a git commit.
# Matches "git commit" with optional flags between git and commit, anywhere in
# a compound command: "cd x && git commit", "git -C path commit", "git -c k=v commit".
# Word-boundary anchors avoid false positives like "git log | grep commit".
COMMAND=$(echo "$INPUT" | jq -r '.tool_input.command // ""')
COMMIT_CALL='(^|[;&|[:space:]])git([[:space:]]+-[cC][[:space:]]*[^[:space:]]+)*[[:space:]]+commit([[:space:]]|$)'
if ! echo "$COMMAND" | grep -qE "$COMMIT_CALL"; then
  echo '{}'
  exit 0
fi

# Take the hash only from git's own "[branch 1234567] message" line: a compound command
# can print other hashes before it. Other tools print "[pid 12345]" or "[Step 1000]" the same way, so
# a short number is not a hash, and there are no more commits than the command has calls.
CALLS=$(echo "$COMMAND" | sed -E "s/'[^']*'|\"[^\"]*\"/Q/g" | grep -oE "$COMMIT_CALL" | wc -l)
OUTPUT=$(echo "$INPUT" | jq -r '.tool_response.stdout // ""' 2>/dev/null)
HASHES=$(echo "$OUTPUT" | sed -nE '/^\[pid [0-9]+\]/d; s/^\[[^]]+ ([a-f0-9]{4,64})\].*/\1/p' |
  grep -E '[a-f]|.{7}' | cut -c1-7 | awk '!seen[$0]++' | head -n $((CALLS > 0 ? CALLS : 1))) # 0: the call is inside quotes

if [ -z "$HASHES" ]; then
  echo '{}'
  exit 0
fi

# Add commits to tracking
. "$(dirname "$0")/lock-tracking.sh" "$CWD"
TMP="${TRACKING_FILE}.$$.tmp"
jq --arg h "$HASHES" '
  ($h | split("\n")) as $new |
  .linkedCommits = ((.linkedCommits // []) + $new | unique) |
  .actions += ($new | map("💾 commit " + .))
' "$TRACKING_FILE" > "$TMP" 2>/dev/null \
  && mv "$TMP" "$TRACKING_FILE" 2>/dev/null || rm -f "$TMP"

echo '{}'
