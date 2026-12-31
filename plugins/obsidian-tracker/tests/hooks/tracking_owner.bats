#!/usr/bin/env bats
# Whose the tracking record is (hooks/tracking-owner.sh)

load helpers

setup() {
  setup_tracking_dir
  create_tracking_file "proj"
}
teardown() {
  teardown_tracking_dir
}

owner() { CLAUDE_PID="$1" "$HOOKS_DIR/tracking-owner.sh" "$TRACKING_FILE"; }

@test "no pid in the record, or no record → unknown" {
  [ "$(owner $$)" = "unknown" ]
  rm "$TRACKING_FILE"
  [ "$(owner $$)" = "unknown" ]
}

@test "a running process → self for its own session, other for the rest" {
  set_owner $$
  [ "$(owner $$)" = "self" ]
  [ "$(owner 1)" = "other" ]
  [ "$(owner "")" = "other" ]
}

@test "a finished process → gone" {
  sleep 0 & finished=$!
  wait "$finished"
  set_owner "$finished"
  [ "$(owner $$)" = "gone" ]
}

@test "a process younger than the record → gone: its number was given away again" {
  set_owner $$ "2026-01-01T00:00:00Z"
  [ "$(owner $$)" = "gone" ]
}
