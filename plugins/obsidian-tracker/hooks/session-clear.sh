#!/bin/bash
# SessionStart:clear — mechanically save raw session to Obsidian vault,
# then leave a marker file for the prompt hook to enrich with a summary.
# Guarantees data is saved even if Claude ignores the prompt hook.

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

# /clear in this session must not end the tracking of another one in the same folder
if [ "$("$(dirname "$0")/tracking-owner.sh" "$TRACKING_FILE")" = "other" ]; then
  echo '{}'
  exit 0
fi

# --- Read tracking data ---
PROJECT=$(jq -r '.project // ""' "$TRACKING_FILE")
GOAL=$(jq -r '.goal // ""' "$TRACKING_FILE")
STARTED_AT=$(jq -r '.startedAt // ""' "$TRACKING_FILE")

if [ -z "$PROJECT" ]; then
  echo '{}'
  exit 0
fi

# --- Resolve vault path ---
CONFIG_FILE="$HOME/.config/obsidian-tracker/config.json"
VAULT=""
if [ -f "$CONFIG_FILE" ]; then
  VAULT=$(jq -r '.vaultPath // ""' "$CONFIG_FILE")
fi
if [ -z "$VAULT" ]; then
  VAULT="${OBSIDIAN_VAULT:-$HOME/Documents/ObsidianVault/Projects}"
fi
VAULT=${VAULT//\$HOME/"$HOME"}
case "$VAULT" in "~" | "~/"*) VAULT="$HOME${VAULT#\~}" ;; esac

# Every exit below keeps the tracking file: it is the only copy of an unsaved session.
VAULT=$(cd "$VAULT" 2>/dev/null && pwd)
if [ -z "$VAULT" ]; then
  echo '{}'
  exit 0
fi

# Same rule as resolveProjectPath() in mcp/handlers.ts: a path strictly inside the vault,
# otherwise a subproject by its short name, if only one fits.
PROJECT_DIR=$(cd "$VAULT/$PROJECT" 2>/dev/null && pwd)
case "$PROJECT_DIR/" in
  "$VAULT"/?*/) ;;
  *)
    NAME=$(printf '%s' "$PROJECT" | sed 's/[][*?\\]/\\&/g') # find reads -name as a pattern
    PROJECT_DIR=$(find -H "$VAULT" -mindepth 1 \( -name Sessions -o -name _archive -o -name ".*" \) -prune -o -type d -name "$NAME" -print0 2>/dev/null |
      while IFS= read -r -d '' dir; do
        if [ -e "$dir/Board.md" ] || [ -e "$dir/!Project Dashboard.md" ] || [ -e "$dir/README.md" ]; then printf '%s\n' "$dir"; fi
      done)
    ;;
esac
# Several projects make a list of paths, which is not a folder.
# If the tracking file cannot be moved away afterwards, the session would be saved again on every start.
if [ ! -d "$PROJECT_DIR" ] || [ ! -w "${CWD}/.claude" ]; then
  echo '{}'
  exit 0
fi

# --- Write raw session to vault ---
SESSIONS_DIR="$PROJECT_DIR/Sessions"
mkdir -p "$SESSIONS_DIR"

DATE=$(date -u +"%Y-%m-%d")
TIME=$(date -u +"%H:%M")
SESSION_FILE="$SESSIONS_DIR/Session - $DATE.md"

# Build actions list
ACTIONS=$(jq -r '.actions[]?' "$TRACKING_FILE" | sed 's/^/- /')
if [ -z "$ACTIONS" ]; then
  ACTIONS="- No actions recorded"
fi

# Calculate duration
DURATION="unknown"
if [ -n "$STARTED_AT" ]; then
  START_EPOCH=$(jq -r '.startedAt | sub("\\..*"; "Z") | fromdateiso8601' "$TRACKING_FILE" 2>/dev/null || echo "")
  if [ -n "$START_EPOCH" ]; then
    NOW_EPOCH=$(date +%s)
    DURATION_MINS=$(( (NOW_EPOCH - START_EPOCH) / 60 ))
    if [ "$DURATION_MINS" -ge 60 ]; then
      DURATION="$((DURATION_MINS / 60))h $((DURATION_MINS % 60))m"
    else
      DURATION="${DURATION_MINS}m"
    fi
  fi
fi

# Append session entry.
# CONTRACT: must match mcp/helpers.ts renderSessionEntry() exactly —
# pinned by the vitest golden test and the bats "format contract" test.
if ! cat >> "$SESSION_FILE" << ENTRY


## Session - ${TIME} UTC (${DURATION})

### Goal
${GOAL:-No goal specified}

### Actions
${ACTIONS}

### Results
(auto-saved)

### Next Time
TBD

---
ENTRY
then
  # Not saved — the tracking file is the only copy, keep it and do not ask to delete it
  echo '{}'
  exit 0
fi

# --- Move tracking file for enrichment ---
mv "$TRACKING_FILE" "${CWD}/.claude/obsidian-session-saved.json"

# Best-effort: ask Claude to add semantic summary. Raw session is already saved above.
# additionalContext reaches the model; a systemMessage is shown to the user only.
jq -n '{
  "hookSpecificOutput": {
    "hookEventName": "SessionStart",
    "additionalContext": "Raw session saved to Obsidian. If .claude/obsidian-session-saved.json exists, call addSessionSummary MCP with completed items and next steps, then delete the file. Brief confirmation."
  }
}'
