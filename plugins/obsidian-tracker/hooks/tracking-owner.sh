#!/bin/bash
# Usage: tracking-owner.sh <tracking file>
# Prints whose the record is: "self", "other" (another Claude session that still runs),
# "gone" (its session has ended) or "unknown" (no pid: an older version or Codex wrote it).
# start-tracking.sh and take-tracking.sh record the owner from CLAUDE_PID.

PID=$(jq -r '.pid // empty' "$1" 2>/dev/null)
[[ "$PID" =~ ^[0-9]+$ ]] || { echo unknown; exit; }

ELAPSED=$(ps -o etime= -p "$PID" 2>/dev/null | awk '{
  n = split($1, t, /[-:]/)
  print t[n] + 60 * t[n-1] + (n > 2 ? 3600 * t[n-2] : 0) + (n > 3 ? 86400 * t[n-3] : 0)
}')
# Small Linux images have no ps, or one without -p: then only whether it runs is known, not since when
if [ -z "$ELAPSED" ] && ! kill -0 "$PID" 2>/dev/null; then
  echo gone
  exit
fi

# A process younger than its record is not the owner: the system gave the number away again
AGE=$(jq -r 'now - (.pidSince // .startedAt | sub("\\..*"; "Z") | fromdateiso8601) | floor' "$1" 2>/dev/null)
if [ -n "$ELAPSED" ] && [ -n "$AGE" ] && [ $((ELAPSED + 2)) -lt "$AGE" ]; then
  echo gone
elif [ "$PID" = "${CLAUDE_PID:-}" ]; then
  echo self
else
  echo other
fi
