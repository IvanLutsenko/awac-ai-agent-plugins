#!/bin/bash
# Start tracking for a project
# Usage: start-tracking.sh <project-name> [goal] [actions...]
#
# Creates .claude/obsidian-tracking.json with ISO timestamp

PROJECT="${1:?Usage: start-tracking.sh <project-name> [goal] [actions...]}"
GOAL="${2:-}"

# Shift past project and goal (if present)
if [ $# -ge 2 ]; then
  shift 2
else
  shift $#
fi

TIMESTAMP=$(date -u +%Y-%m-%dT%H:%M:%SZ)

# One record per folder, and it is the only copy of its actions. The record of a running session stays;
# what a finished one left is saved to the vault first. Codex has no hooks: there a new record replaces the old one.
FILE=.claude/obsidian-tracking.json
HOOKS="$(dirname "$0")/../hooks"
mkdir -p .claude
[ -d "$HOOKS" ] && . "$HOOKS/lock-tracking.sh" "$PWD" 10
if [ -e "$FILE" ] && [ ! -r "$FILE" ]; then
  echo "Tracking was not started, the record cannot be read: $PWD/$FILE" >&2
  exit 1
fi
if [ -d "$HOOKS" ] && [ -s "$FILE" ] && BROKEN=$("$HOOKS/broken-tracking.sh" "$PWD/$FILE"); then
  echo "$BROKEN"
  [ ! -e "$FILE" ] || exit 1
elif [ -d "$HOOKS" ] && [ -s "$FILE" ]; then
  case "$("$HOOKS/tracking-owner.sh" "$FILE")" in
    self | other)
      echo "Tracking is already active: project=$(jq -r .project "$FILE"), nothing was changed"
      exit 0 ;;
  esac
  jq -n --arg cwd "$PWD" '{cwd: $cwd}' | "$HOOKS/session-clear.sh" >/dev/null 2>&1
  if [ -f "$FILE" ]; then
    echo "The record of a finished session was not saved, nothing was changed: project=$(jq -r .project "$FILE"), $PWD/$FILE"
    exit 0
  fi
fi

python3 - "$PROJECT" "$GOAL" "$TIMESTAMP" "$@" > "$FILE.$$.tmp" <<'PY' && mv "$FILE.$$.tmp" "$FILE" || { rm -f "$FILE.$$.tmp"; echo "Tracking was not started" >&2; exit 1; }
import json
import os
import sys

project, goal, timestamp, *actions = sys.argv[1:]
json.dump(
    {
        "project": project,
        "goal": goal,
        "actions": actions,
        "startedAt": timestamp,
        # The Claude process, so that hooks of another session in this folder leave the file alone
        **({"pid": int(os.environ["CLAUDE_PID"])} if os.environ.get("CLAUDE_PID", "").isdigit() else {}),
    },
    sys.stdout,
    ensure_ascii=False,
    indent=2,
)
sys.stdout.write("\n")
PY

echo "Tracking started: project=$PROJECT, goal=$GOAL, started=$TIMESTAMP"
