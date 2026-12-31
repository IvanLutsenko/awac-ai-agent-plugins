#!/usr/bin/env bats
# A session that goes on with the tracking of a finished one (hooks/take-tracking.sh)

load helpers

setup() {
  setup_tracking_dir
}
teardown() {
  teardown_tracking_dir
}

finished_pid() { sleep 0 & wait $!; echo $!; }

@test "the record of a finished session gets the new owner, the rest stays" {
  create_tracking_file "proj"
  set_owner "$(finished_pid)" "2026-01-01T00:00:00Z"
  before=$(jq -S 'del(.pid, .pidSince)' "$TRACKING_FILE")
  CLAUDE_PID=$$ "$HOOKS_DIR/take-tracking.sh" "$TRACKING_FILE"
  [ "$(jq .pid "$TRACKING_FILE")" -eq $$ ]
  [ "$(CLAUDE_PID=$$ "$HOOKS_DIR/tracking-owner.sh" "$TRACKING_FILE")" = "self" ] # not "gone": pidSince is new too
  [ "$(jq -S 'del(.pid, .pidSince)' "$TRACKING_FILE")" = "$before" ]
  [ "$(ls -A "$TRACKING_DIR")" = "obsidian-tracking.json" ]
}

@test "the record of a running session, or one without an owner, is not taken" {
  create_tracking_file "proj"
  before=$(cat "$TRACKING_FILE")
  CLAUDE_PID=$$ "$HOOKS_DIR/take-tracking.sh" "$TRACKING_FILE"
  [ "$(cat "$TRACKING_FILE")" = "$before" ]

  set_owner $$
  before=$(cat "$TRACKING_FILE")
  CLAUDE_PID=1 "$HOOKS_DIR/take-tracking.sh" "$TRACKING_FILE"
  [ "$(cat "$TRACKING_FILE")" = "$before" ]
}

@test "without a numeric CLAUDE_PID nothing changes and nothing is printed" {
  create_tracking_file "proj"
  set_owner "$(finished_pid)"
  before=$(cat "$TRACKING_FILE")
  for pid in "" "12x"; do
    CLAUDE_PID="$pid" run "$HOOKS_DIR/take-tracking.sh" "$TRACKING_FILE"
    [ -z "$output" ] || return 1
    [ "$(cat "$TRACKING_FILE")" = "$before" ] || return 1
  done
}
