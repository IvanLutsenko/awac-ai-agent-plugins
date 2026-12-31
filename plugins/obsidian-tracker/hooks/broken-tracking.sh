#!/bin/bash
# Usage: broken-tracking.sh <tracking file>
# A record without a readable project cannot be saved or continued: put it aside and print a message that
# names it. Exit 1 and print nothing when the record is fine or there is none. The caller holds the lock.

[ -f "$1" ] && command -v jq >/dev/null || exit 1
FILE="$1"
if [ -r "$1" ]; then
  PROJECT=$(jq -rs 'select(length == 1) | .[0].project | strings' "$1" 2>/dev/null) && [ -n "$PROJECT" ] && exit 1
  [ -f "$1" ] || exit 1 # saved by another session meanwhile
  ASIDE="${1%.json}.broken.$(date +%s).$$.json"
  mv "$1" "$ASIDE" 2>/dev/null && FILE="$ASIDE"
fi
echo "The tracking record cannot be read and was not saved to the vault: $FILE"
