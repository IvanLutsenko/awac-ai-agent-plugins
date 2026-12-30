#!/bin/bash
# Usage: take-tracking.sh <tracking file>
# A session that goes on with the tracking of a finished one (claude --resume) has another pid:
# record it as the owner.

[[ "${CLAUDE_PID:-}" =~ ^[0-9]+$ ]] || exit 0
[ "$("$(dirname "$0")/tracking-owner.sh" "$1")" = "gone" ] || exit 0
TMP="$1.$$.tmp" # other hooks write at the same time
jq --argjson pid "$CLAUDE_PID" '.pid = $pid | .pidSince = (now | todate)' "$1" > "$TMP" && mv "$TMP" "$1" || rm -f "$TMP"
