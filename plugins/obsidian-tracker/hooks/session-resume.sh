#!/bin/bash
# SessionStart:compact|resume — remind about active tracking
# Command-type hook: never errors even if MCP is unavailable

INPUT=$(cat)
CWD=$(echo "$INPUT" | jq -r '.cwd // "."')

TRACKING_FILE="${CWD}/.claude/obsidian-tracking.json"

. "$(dirname "$0")/lock-tracking.sh" "$CWD" 10
if BROKEN=$("$(dirname "$0")/broken-tracking.sh" "$TRACKING_FILE"); then
  jq -n --arg message "$BROKEN" '{systemMessage: $message}'
  exit 0
fi
if [ ! -f "$TRACKING_FILE" ]; then
  echo '{}'
  exit 0
fi

"$(dirname "$0")/take-tracking.sh" "$TRACKING_FILE"

PROJECT=$(jq -r '.project // "unknown"' "$TRACKING_FILE" 2>/dev/null)
GOAL=$(jq -r '.goal // ""' "$TRACKING_FILE" 2>/dev/null)

jq -n --arg project "$PROJECT" --arg goal "$GOAL" '{
  "systemMessage": ("Obsidian Tracking active: " + $project + (if $goal != "" then " — " + $goal else "" end))
}'
