#!/bin/bash
# Usage: take-tracking.sh <tracking file>
# A session that goes on with the tracking of a finished one (claude --resume) has another pid:
# record it as the owner. The hook that calls this holds the lock.

[[ "${CLAUDE_PID:-}" =~ ^[0-9]+$ ]] || exit 0
[ "$("$(dirname "$0")/tracking-owner.sh" "$1")" = "gone" ] || exit 0
TMP="$1.$$.tmp"
jq --argjson pid "$CLAUDE_PID" '.pid = $pid | .pidSince = (now | todate)' "$1" > "$TMP" && mv "$TMP" "$1" || rm -f "$TMP"
