#!/usr/bin/env bats
# Tests for hooks/session-startup.sh (SessionStart:startup)

load helpers

setup() { setup_tracking_dir; setup_vault; }
teardown() { teardown_tracking_dir; teardown_vault; }

@test "no tracking file → empty JSON (tracking starts on first command)" {
  rm -f "$TRACKING_FILE"
  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-startup.sh")
  assert_valid_json "$result"
  [ "$result" = "{}" ]
}

@test "recent tracking file (<300s) → active session message" {
  create_tracking_file "active-project" "doing stuff"
  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-startup.sh")
  assert_valid_json "$result"
  msg=$(echo "$result" | jq -r '.systemMessage')
  [[ "$msg" == *"active-project"* ]]
}

@test "recent tracking file is not an orphan in any time zone" {
  create_tracking_file "active-project" "doing stuff"
  for tz in Asia/Almaty America/New_York; do
    result=$(hook_input "$TEST_DIR" | TZ=$tz "$HOOKS_DIR/session-startup.sh")
    assert_json_field "$result" ".systemMessage" "Tracking active: active-project"
  done
}

@test "stale tracking file is an orphan west of UTC too" {
  setup_vault_project "stale-project"
  create_tracking_file "stale-project" "old goal" "$(jq -nr 'now - 600 | todate')"
  result=$(hook_input "$TEST_DIR" | TZ=America/New_York "$HOOKS_DIR/session-startup.sh")
  assert_json_field "$result" ".systemMessage" "Orphan session [stale-project] saved to vault."
}

@test "stale tracking file (>300s) → orphan recovery" {
  # Create tracking file with old timestamp (10 minutes ago)
  if command -v gdate &>/dev/null; then
    OLD_TS=$(gdate -d "10 minutes ago" -u +%Y-%m-%dT%H:%M:%SZ)
  else
    OLD_TS=$(date -u -v-10M +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u +%Y-%m-%dT%H:%M:%SZ)
  fi
  setup_vault_project "parent/stale-project"
  create_tracking_file "stale-project" "old goal" "$OLD_TS"

  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-startup.sh")
  assert_valid_json "$result"
  msg=$(echo "$result" | jq -r '.systemMessage')
  [ "$msg" = "Orphan session [stale-project] saved to vault." ]
  grep -q "old goal" "$VAULT_DIR/parent/stale-project/Sessions/Session - "*.md
  [ ! -f "$TRACKING_FILE" ]
}

@test "orphan whose project is not in the vault → says it was not saved, keeps the record" {
  create_tracking_file "gone-project" "old goal" "$(jq -nr 'now - 600 | todate')"
  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-startup.sh")
  msg=$(echo "$result" | jq -r '.systemMessage')
  [[ "$msg" == "Orphan session [gone-project] was NOT saved"* ]] || return 1
  [[ "$msg" == *"$TRACKING_FILE"* ]] || return 1
  [ -f "$TRACKING_FILE" ]
}

@test "old tracking of a session that still runs is not an orphan" {
  setup_vault_project "busy-project"
  create_tracking_file "busy-project" "goal" "$(jq -nr 'now - 600 | todate')"
  set_owner 1 # always running
  result=$(hook_input "$TEST_DIR" | CLAUDE_PID=$$ "$HOOKS_DIR/session-startup.sh")
  assert_json_field "$result" ".systemMessage" "Tracking active in another session: busy-project"
  [ -f "$TRACKING_FILE" ]
  [ -z "$(find "$VAULT_DIR" -name 'Session - *')" ]
}

@test "a session that goes on with recent tracking becomes its owner" {
  sleep 0 & finished=$!
  wait "$finished"
  create_tracking_file "recent-project" "goal" "$(jq -nr 'now - 60 | todate')"
  set_owner "$finished"
  result=$(hook_input "$TEST_DIR" | CLAUDE_PID=$$ "$HOOKS_DIR/session-startup.sh")
  assert_json_field "$result" ".systemMessage" "Tracking active: recent-project"
  [ "$(jq .pid "$TRACKING_FILE")" = "$$" ]

  create_tracking_file "recent-project" # no pid: an older version or Codex, the owner is unknown
  hook_input "$TEST_DIR" | CLAUDE_PID=$$ "$HOOKS_DIR/session-startup.sh" >/dev/null
  [ "$(jq 'has("pid")' "$TRACKING_FILE")" = "false" ]
}

@test "tracking of a finished session is an orphan, also when its pid belongs to a later process" {
  setup_vault_project "stale-project"
  sleep 0 & finished=$!
  wait "$finished"
  sleep 30 3>&- & later=$!
  for pid in "$finished" "$later"; do
    started=$(jq -nr 'now - 600 | todate')
    create_tracking_file "stale-project" "old goal" "$started"
    set_owner "$pid" "$started"
    result=$(hook_input "$TEST_DIR" | CLAUDE_PID=$$ "$HOOKS_DIR/session-startup.sh")
    [ "$(echo "$result" | jq -r .systemMessage)" = "Orphan session [stale-project] saved to vault." ] || { kill "$later"; return 1; }
  done
  kill "$later"
}

@test "orphan in a folder with a quote in its name is saved" {
  setup_vault_project "stale-project"
  create_tracking_file "stale-project" "old goal" "$(jq -nr 'now - 600 | todate')"
  odd="$TEST_DIR/a\"b\\c"
  mkdir "$odd"
  mv "$TRACKING_DIR" "$odd/.claude"
  jq -n --arg cwd "$odd" '{cwd: $cwd}' | "$HOOKS_DIR/session-startup.sh" >/dev/null
  grep -q "old goal" "$VAULT_DIR/stale-project/Sessions/Session - "*.md
}

@test "no hookSpecificOutput in any path" {
  # Test no-file path
  rm -f "$TRACKING_FILE"
  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-startup.sh")
  has_hso=$(echo "$result" | jq 'has("hookSpecificOutput")')
  [ "$has_hso" = "false" ]

  # Test active-session path
  create_tracking_file
  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-startup.sh")
  has_hso=$(echo "$result" | jq 'has("hookSpecificOutput")')
  [ "$has_hso" = "false" ]
}

@test "no tracking file → no systemMessage" {
  rm -f "$TRACKING_FILE"
  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-startup.sh")
  [ "$result" = "{}" ]
}
