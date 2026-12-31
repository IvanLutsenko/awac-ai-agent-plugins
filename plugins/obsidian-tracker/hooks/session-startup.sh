#!/bin/bash
# SessionStart:startup — orphan recovery only
# Tracking now starts on first project interaction (commands), not on startup.

INPUT=$(cat)
CWD=$(echo "$INPUT" | jq -r '.cwd // "."')

TRACKING_FILE="${CWD}/.claude/obsidian-tracking.json"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
. "$SCRIPT_DIR/lock-tracking.sh" "$CWD" 10

if BROKEN=$("$SCRIPT_DIR/broken-tracking.sh" "$TRACKING_FILE"); then
  jq -n --arg message "$BROKEN" '{systemMessage: $message}'
  exit 0
fi

# Orphaned session from previous terminal close
if [ -f "$TRACKING_FILE" ]; then
  STARTED_AT=$(jq -r '.startedAt // ""' "$TRACKING_FILE" 2>/dev/null)
  PROJECT=$(jq -r '.project // "unknown"' "$TRACKING_FILE" 2>/dev/null)

  if [ "$("$SCRIPT_DIR/tracking-owner.sh" "$TRACKING_FILE")" = "other" ]; then
    jq -n --arg project "$PROJECT" '{
      "systemMessage": ("Tracking active in another session: " + $project)
    }'
    exit 0
  fi

  IS_STALE=false
  if [ -n "$STARTED_AT" ]; then
    # startedAt is UTC. jq parses it the same way on macOS and Linux, `date` does not.
    STARTED_EPOCH=$(jq -r '.startedAt | sub("\\..*"; "Z") | fromdateiso8601' "$TRACKING_FILE" 2>/dev/null || echo 0)
    NOW_EPOCH=$(date +%s)
    AGE=$(( NOW_EPOCH - STARTED_EPOCH ))
    [ "$AGE" -gt 300 ] && IS_STALE=true
  fi

  if [ "$IS_STALE" = true ]; then
    # Orphaned session — save to vault. session-clear.sh moves the tracking file only after it has saved.
    jq -n --arg cwd "$CWD" '{cwd: $cwd}' | "$SCRIPT_DIR/session-clear.sh" >/dev/null 2>&1
    if [ -f "$TRACKING_FILE" ]; then
      jq -n --arg project "$PROJECT" --arg file "$TRACKING_FILE" '{
        "systemMessage": ("Orphan session [" + $project + "] was NOT saved: the vault has no single project with this name, or a folder cannot be written. The record is kept: " + $file)
      }'
    else
      jq -n --arg project "$PROJECT" '{
        "systemMessage": ("Orphan session [" + $project + "] saved to vault.")
      }'
    fi
  else
    # Active session (recent) — go on with it
    "$SCRIPT_DIR/take-tracking.sh" "$TRACKING_FILE"
    jq -n --arg project "$PROJECT" '{
      "systemMessage": ("Tracking active: " + $project)
    }'
  fi
  exit 0
fi

# No tracking file — do nothing. Tracking starts on first /where-was-i, /projects, /task, etc.
echo '{}'
