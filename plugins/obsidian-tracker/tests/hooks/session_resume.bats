#!/usr/bin/env bats
# Tests for hooks/session-resume.sh (SessionStart:compact|resume)

load helpers

setup() { setup_tracking_dir; }
teardown() { teardown_tracking_dir; }

@test "no tracking file → empty JSON" {
  rm -f "$TRACKING_FILE"
  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-resume.sh")
  assert_valid_json "$result"
  [ "$result" = "{}" ]
}

@test "tracking file exists → systemMessage with project name" {
  create_tracking_file "resume-project" "my goal"
  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-resume.sh")
  assert_valid_json "$result"
  assert_json_has "$result" '.systemMessage'
  msg=$(echo "$result" | jq -r '.systemMessage')
  [[ "$msg" == *"resume-project"* ]]
}

@test "goal is included in systemMessage" {
  create_tracking_file "proj" "fix the auth bug"
  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-resume.sh")
  msg=$(echo "$result" | jq -r '.systemMessage')
  [[ "$msg" == *"fix the auth bug"* ]]
}

@test "empty goal → no dash separator" {
  create_tracking_file "proj" ""
  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-resume.sh")
  msg=$(echo "$result" | jq -r '.systemMessage')
  [[ "$msg" == *"proj"* ]] || return 1
  # Should not have trailing " — "
  [[ "$msg" != *" — "* ]]
}

@test "a resumed session becomes the owner, but not of a file of a running session" {
  sleep 0 & finished=$!
  wait "$finished"
  create_tracking_file "proj" "goal" "$(jq -nr 'now - 600 | todate')"
  set_owner "$finished"
  hook_input "$TEST_DIR" | CLAUDE_PID=$$ "$HOOKS_DIR/session-resume.sh" >/dev/null
  [ "$(jq .pid "$TRACKING_FILE")" = "$$" ]
  [ "$(CLAUDE_PID=1 "$HOOKS_DIR/tracking-owner.sh" "$TRACKING_FILE")" = "other" ]

  create_tracking_file "proj" "goal"
  set_owner 1
  hook_input "$TEST_DIR" | CLAUDE_PID=$$ "$HOOKS_DIR/session-resume.sh" >/dev/null
  [ "$(jq .pid "$TRACKING_FILE")" = "1" ]
}

@test "a resumed session that got the same pid number is the owner again" {
  create_tracking_file "proj"
  set_owner $$ "$(jq -nr 'now - 86400 | todate')" # this process is younger
  [ "$(CLAUDE_PID=1 "$HOOKS_DIR/tracking-owner.sh" "$TRACKING_FILE")" = "gone" ]
  hook_input "$TEST_DIR" | CLAUDE_PID=$$ "$HOOKS_DIR/session-resume.sh" >/dev/null
  [ "$(CLAUDE_PID=1 "$HOOKS_DIR/tracking-owner.sh" "$TRACKING_FILE")" = "other" ]
}

@test "compaction does not write to the record of its own session" {
  create_tracking_file "proj"
  set_owner $$
  before=$(ls -i "$TRACKING_FILE")
  hook_input "$TEST_DIR" | CLAUDE_PID=$$ "$HOOKS_DIR/session-resume.sh" >/dev/null
  [ "$(ls -i "$TRACKING_FILE")" = "$before" ]
}

@test "a running owner is seen without a readable date and without ps" {
  for date in '"2026-01-01T00:00:00+00:00"' '""' null 5; do
    echo "{\"project\":\"p\",\"actions\":[],\"startedAt\":$date,\"pid\":$$}" > "$TRACKING_FILE"
    [ "$(CLAUDE_PID=1 "$HOOKS_DIR/tracking-owner.sh" "$TRACKING_FILE")" = "other" ] || return 1
  done
  mkdir "$TEST_DIR/bin"
  ln -s "$(command -v jq)" "$(command -v awk)" "$TEST_DIR/bin/"
  [ "$(PATH="$TEST_DIR/bin" CLAUDE_PID=1 "$HOOKS_DIR/tracking-owner.sh" "$TRACKING_FILE")" = "other" ]
  sleep 0 & finished=$!
  wait "$finished"
  set_owner "$finished"
  [ "$(PATH="$TEST_DIR/bin" CLAUDE_PID=1 "$HOOKS_DIR/tracking-owner.sh" "$TRACKING_FILE")" = "gone" ]
}

@test "no hookSpecificOutput" {
  create_tracking_file
  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-resume.sh")
  has_hso=$(echo "$result" | jq 'has("hookSpecificOutput")')
  [ "$has_hso" = "false" ]
}
