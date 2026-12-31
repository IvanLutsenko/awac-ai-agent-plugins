#!/usr/bin/env bats
# Tests for hooks/session-clear.sh (SessionStart:clear)
# New behavior: bash writes raw session to vault, moves tracking file

load helpers

setup() {
  setup_tracking_dir
  setup_vault
}

teardown() {
  teardown_tracking_dir
  teardown_vault
}

@test "no tracking file → empty JSON" {
  rm -f "$TRACKING_FILE"
  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-clear.sh")
  assert_valid_json "$result"
  [ "$result" = "{}" ]
}

@test "tracking file exists + vault project → asks the model for a summary via additionalContext" {
  create_tracking_file "test-project" "fix bugs"
  setup_vault_project "test-project"
  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-clear.sh")
  assert_valid_json "$result"
  assert_json_field "$result" '.hookSpecificOutput.hookEventName' "SessionStart"
  [[ "$(echo "$result" | jq -r '.hookSpecificOutput.additionalContext')" == *addSessionSummary* ]]
}

@test "writes session entry to vault" {
  create_tracking_file "test-project" "fix bugs"
  setup_vault_project "test-project"
  hook_input "$TEST_DIR" | "$HOOKS_DIR/session-clear.sh" >/dev/null
  session_file=$(ls "$VAULT_DIR/test-project/Sessions/Session - "*.md 2>/dev/null | head -1)
  [ -n "$session_file" ]
  grep -q "fix bugs" "$session_file"
}

@test "session entry contains actions" {
  create_tracking_file_with_actions "test-project"
  setup_vault_project "test-project"
  hook_input "$TEST_DIR" | "$HOOKS_DIR/session-clear.sh" >/dev/null
  session_file=$(ls "$VAULT_DIR/test-project/Sessions/Session - "*.md 2>/dev/null | head -1)
  grep -q "existing.kt" "$session_file"
}

@test "moves tracking file to obsidian-session-saved.json" {
  create_tracking_file "test-project"
  setup_vault_project "test-project"
  hook_input "$TEST_DIR" | "$HOOKS_DIR/session-clear.sh" >/dev/null
  [ ! -f "$TRACKING_FILE" ]
  [ -f "$TRACKING_DIR/obsidian-session-saved.json" ]
}

@test "session file cannot be written → returns {}, tracking file stays" {
  create_tracking_file "test-project" "fix bugs"
  setup_vault_project "test-project"
  mkdir "$VAULT_DIR/test-project/Sessions/Session - $(date -u +%Y-%m-%d).md"
  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-clear.sh" 2>/dev/null)
  [ "$result" = "{}" ]
  [ -f "$TRACKING_FILE" ]
  [ ! -f "$TRACKING_DIR/obsidian-session-saved.json" ]
}

@test "project dir not found → returns {}, tracking file stays" {
  create_tracking_file "nonexistent-project"
  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-clear.sh")
  [ "$result" = "{}" ]
  [ -f "$TRACKING_FILE" ]
}

@test "subproject by its short name → saved in the subproject" {
  name='child [1] \b ' # a bracket, a backslash and a space at the end
  jq -n --arg name "$name" '{project: $name, goal: "fix bugs", actions: [], startedAt: "2026-01-01T00:00:00Z"}' > "$TRACKING_FILE"
  setup_vault_project "parent/$name"
  setup_vault_project "_archive/$name"
  setup_vault_project "other/Sessions/$name"
  setup_vault_project ".trash/$name"
  mkdir -p "$VAULT_DIR/notes/$name" # no board, dashboard or README: not a project
  hook_input "$TEST_DIR" | "$HOOKS_DIR/session-clear.sh" >/dev/null
  grep -q "fix bugs" "$VAULT_DIR/parent/$name/Sessions/Session - "*.md
  [ ! -f "$TRACKING_FILE" ]
  [ "$(find "$VAULT_DIR" -name 'Session - *' | wc -l)" -eq 1 ]
}

@test "names that lead out of the vault → returns {}, nothing written, tracking file stays" {
  root="$VAULT_DIR"
  VAULT_DIR="$root/vault"
  mkdir -p "$VAULT_DIR" "$root/outside"
  echo "{\"vaultPath\":\"$VAULT_DIR\"}" > "$CONFIG_FILE"
  for name in . .. / ../outside alpha/../..; do
    create_tracking_file "$name"
    result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-clear.sh")
    [ "$result" = "{}" ]
    [ -f "$TRACKING_FILE" ]
  done
  VAULT_DIR="$root"
  [ -z "$(find "$root" -name 'Session*')" ]
}

@test "vault is missing → returns {}, nothing written, tracking file stays" {
  echo "{\"vaultPath\":\"$VAULT_DIR/gone\"}" > "$CONFIG_FILE"
  create_tracking_file "${TEST_DIR#/}"
  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-clear.sh")
  [ "$result" = "{}" ]
  [ -f "$TRACKING_FILE" ]
  [ ! -e "$TEST_DIR/Sessions" ]
}

@test "a line break in a parent folder does not lead to a folder next to the hook" {
  create_tracking_file "child"
  parent="a"$'\n'"b"
  setup_vault_project "$parent/child"
  mkdir -p "$TEST_DIR/b/child"
  touch "$TEST_DIR/b/child/Board.md"
  (cd "$TEST_DIR" && hook_input "$TEST_DIR" | "$HOOKS_DIR/session-clear.sh" >/dev/null)
  [ ! -e "$TEST_DIR/b/child/Sessions" ]
  [ -n "$(ls "$VAULT_DIR/$parent/child/Sessions")" ]
}

@test "tracking file cannot be moved away → nothing is saved, so nothing is saved twice" {
  create_tracking_file "test-project"
  setup_vault_project "test-project"
  chmod 555 "$TRACKING_DIR"
  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-clear.sh")
  chmod 755 "$TRACKING_DIR"
  [ "$result" = "{}" ]
  [ -z "$(find "$VAULT_DIR" -name 'Session - *')" ]
}

@test "short name fits two subprojects → returns {}, nothing written, tracking file stays" {
  create_tracking_file "child"
  setup_vault_project "a/child"
  setup_vault_project "b/child"
  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-clear.sh")
  [ "$result" = "{}" ]
  [ -f "$TRACKING_FILE" ]
  [ -z "$(find "$VAULT_DIR" -name 'Session - *')" ]
}

@test "/clear does not end the tracking of another session, but ends its own" {
  setup_vault_project "test-project"
  create_tracking_file "test-project"
  set_owner 1
  result=$(hook_input "$TEST_DIR" | CLAUDE_PID=$$ "$HOOKS_DIR/session-clear.sh")
  [ "$result" = "{}" ]
  [ -f "$TRACKING_FILE" ]
  [ -z "$(find "$VAULT_DIR" -name 'Session - *')" ]

  hook_input "$TEST_DIR" | CLAUDE_PID=1 "$HOOKS_DIR/session-clear.sh" >/dev/null
  [ ! -f "$TRACKING_FILE" ]
  [ -n "$(find "$VAULT_DIR" -name 'Session - *')" ]
}

@test "vault path with ~ and the duration of the session" {
  mkdir -p "$HOME/notes/test-project"
  touch "$HOME/notes/test-project/Board.md"
  echo '{"vaultPath":"~/notes"}' > "$CONFIG_FILE"
  create_tracking_file "test-project" "goal" "$(jq -nr 'now - 3900 | todate')"
  hook_input "$TEST_DIR" | "$HOOKS_DIR/session-clear.sh" >/dev/null
  grep -q "UTC (1h 5m)" "$HOME/notes/test-project/Sessions/Session - "*.md
}

@test "a home folder with special characters" {
  HOME="$HOME/a&b|c"
  mkdir -p "$HOME/.config/obsidian-tracker"
  for project in tilde variable; do
    mkdir -p "$HOME/notes/$project"
    [ "$project" = tilde ] && vault='~/notes' || vault='$HOME/notes'
    jq -n --arg v "$vault" '{vaultPath: $v}' > "$HOME/.config/obsidian-tracker/config.json"
    create_tracking_file "$project"
    hook_input "$TEST_DIR" | "$HOOKS_DIR/session-clear.sh" >/dev/null
    [ ! -f "$TRACKING_FILE" ] || return 1
  done
}

@test "a record with an empty project is put aside" {
  echo '{"project":"","goal":"x","actions":[],"startedAt":"2026-01-01T00:00:00Z"}' > "$TRACKING_FILE"
  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-clear.sh")
  echo "$result" | jq -r .systemMessage | grep -qF "$TRACKING_DIR/obsidian-tracking.broken."
  [ ! -f "$TRACKING_FILE" ]
}

@test "format contract: entry structure matches mcp renderSessionEntry golden" {
  # CONTRACT: mirrors mcp/helpers.ts renderSessionEntry() (vitest golden test).
  # Section headers, their order, and the trailing --- must stay identical.
  create_tracking_file "test-project" "fix bugs"
  setup_vault_project "test-project"
  hook_input "$TEST_DIR" | "$HOOKS_DIR/session-clear.sh" >/dev/null
  session_file=$(ls "$VAULT_DIR/test-project/Sessions/Session - "*.md 2>/dev/null | head -1)

  structure=$(grep -E '^(## |### |---)' "$session_file" | head -6)
  expected='## Session - '
  echo "$structure" | head -1 | grep -qE '^## Session - [0-9]{2}:[0-9]{2} UTC \(' 
  [ "$(echo "$structure" | sed -n 2p)" = "### Goal" ]
  [ "$(echo "$structure" | sed -n 3p)" = "### Actions" ]
  [ "$(echo "$structure" | sed -n 4p)" = "### Results" ]
  [ "$(echo "$structure" | sed -n 5p)" = "### Next Time" ]
  [ "$(echo "$structure" | sed -n 6p)" = "---" ]
}
