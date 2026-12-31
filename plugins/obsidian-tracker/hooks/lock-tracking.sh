#!/bin/bash
# Source it: . lock-tracking.sh <folder of the session> [seconds to wait, 2 by default]
# Hooks of one folder run at the same time, and each reads and rewrites the tracking file. The lock is on
# the .claude folder itself and ends with the process that took it: there is nothing to clean up.
# shortcut: without perl, or after that time, the hook goes on without the lock. The time must be shorter than
# the timeout of the hook in plugin.json: a stopped hook records nothing.

if [ -z "$TRACKING_LOCKED" ] && [ -d "$1/.claude" ] && [ -r "$1/.claude" ] && { exec 9< "$1/.claude"; } 2>/dev/null; then
  perl -e 'open(my $dir, "<&=", 9) or exit; $SIG{ALRM} = sub { exit }; alarm $ARGV[0]; flock($dir, 2)' "${2:-2}" 2>/dev/null
  export TRACKING_LOCKED=1 # session-clear.sh also runs inside the others
fi
