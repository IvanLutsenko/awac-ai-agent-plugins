#!/usr/bin/env bats
# Several hooks in one folder at the same moment (hooks/lock-tracking.sh)

load helpers

setup() {
  setup_tracking_dir
  setup_vault
  setup_vault_project "proj"
}
teardown() {
  teardown_tracking_dir
  teardown_vault
}

saved_sessions() { cat "$VAULT_DIR"/proj/Sessions/*.md 2>/dev/null | grep -c "^### Goal"; }

@test "parallel edits keep every action" {
  create_tracking_file "proj"
  for i in 1 2 3 4 5 6; do
    tool_input_edit "$TEST_DIR" "/x/f$i.kt" | "$HOOKS_DIR/track-action.sh" >/dev/null &
  done
  wait
  [ "$(jq '.actions | length' "$TRACKING_FILE")" -eq 6 ]
}

@test "sessions that start together save an orphan once" {
  create_tracking_file "proj" "goal" "$(jq -nr 'now - 600 | todate')"
  for i in 1 2 3; do
    hook_input "$TEST_DIR" | "$HOOKS_DIR/session-startup.sh" >/dev/null &
  done
  wait
  [ "$(saved_sessions)" -eq 1 ]
  [ ! -f "$TRACKING_FILE" ]
}

@test "a start and a resume at once: the record is either saved or goes on" {
  sleep 0 & finished=$!
  wait "$finished"
  for i in 1 2 3 4 5; do
    rm -f "$VAULT_DIR"/proj/Sessions/*.md "$TRACKING_FILE"
    create_tracking_file "proj" "goal" "$(jq -nr 'now - 600 | todate')"
    set_owner "$finished"
    hook_input "$TEST_DIR" | CLAUDE_PID=1 "$HOOKS_DIR/session-startup.sh" > "$TEST_DIR/start.json" &
    hook_input "$TEST_DIR" | CLAUDE_PID=$$ "$HOOKS_DIR/session-resume.sh" >/dev/null &
    wait
    if [ -f "$TRACKING_FILE" ]; then
      [ "$(saved_sessions)" -eq 0 ] || return 1
      grep -q "in another session: proj" "$TEST_DIR/start.json" || return 1
    else
      [ "$(saved_sessions)" -eq 1 ] || return 1
      grep -q "saved to vault" "$TEST_DIR/start.json" || return 1
    fi
  done
}

@test "a hook waits for the lock, and a killed holder does not keep it" {
  create_tracking_file "proj"
  (
    . "$HOOKS_DIR/lock-tracking.sh" "$TEST_DIR"
    touch "$TEST_DIR/held"
    sleep 1
    rm "$TEST_DIR/held"
  ) 3>&- &
  for i in $(seq 40); do [ -f "$TEST_DIR/held" ] && break; sleep 0.05; done
  [ -f "$TEST_DIR/held" ]
  tool_input_edit "$TEST_DIR" "/x/one.kt" | "$HOOKS_DIR/track-action.sh" >/dev/null
  [ ! -f "$TEST_DIR/held" ]
  [ "$(jq '.actions | length' "$TRACKING_FILE")" -eq 1 ]
  wait

  bash -c '. "$0" "$1"; kill -9 $$' "$HOOKS_DIR/lock-tracking.sh" "$TEST_DIR" || true
  SECONDS=0
  tool_input_edit "$TEST_DIR" "/x/two.kt" | "$HOOKS_DIR/track-action.sh" >/dev/null
  [ "$SECONDS" -lt 2 ]
  [ "$(jq '.actions | length' "$TRACKING_FILE")" -eq 2 ]
  [ "$(ls -A "$TRACKING_DIR")" = "obsidian-tracking.json" ]
}

@test "parallel commits are all recorded" {
  create_tracking_file "proj"
  for i in 1 2 3 4 5 6; do
    tool_input_bash "$TEST_DIR" "git commit -m x" "[main abc123$i] x" | "$HOOKS_DIR/track-commit.sh" >/dev/null &
  done
  wait
  [ "$(jq '.linkedCommits | length' "$TRACKING_FILE")" -eq 6 ]
}

@test "/clear or a new start in several panes saves a finished session once" {
  for i in 1 2 3; do
    rm -f "$VAULT_DIR"/proj/Sessions/*.md
    create_tracking_file "proj"
    for pane in 1 2 3; do hook_input "$TEST_DIR" | "$HOOKS_DIR/session-clear.sh" >/dev/null & done
    wait
    [ "$(saved_sessions)" -eq 1 ] || return 1

    rm -f "$VAULT_DIR"/proj/Sessions/*.md
    create_tracking_file "proj"
    cd "$TEST_DIR"
    for pane in 1 2 3; do CLAUDE_PID=$$ "$SCRIPTS_DIR/start-tracking.sh" "next" > "$TEST_DIR/out.$pane" & done
    wait
    [ "$(saved_sessions)" -eq 1 ] || return 1
    [ "$(cat "$TEST_DIR"/out.* | grep -c "Tracking started")" -eq 1 ] || return 1
  done
}

@test "a save inside another hook does not wait for the lock of that hook" {
  create_tracking_file "proj" "goal" "$(jq -nr 'now - 600 | todate')"
  SECONDS=0
  hook_input "$TEST_DIR" | "$HOOKS_DIR/session-startup.sh" >/dev/null
  [ "$(saved_sessions)" -eq 1 ]
  [ "$SECONDS" -lt 8 ]
}

@test "a hook does not wait longer than Claude Code lets it run" {
  create_tracking_file "proj"
  (
    . "$HOOKS_DIR/lock-tracking.sh" "$TEST_DIR"
    touch "$TEST_DIR/held"
    sleep 6
    rm "$TEST_DIR/held"
  ) 3>&- &
  for i in $(seq 40); do [ -f "$TEST_DIR/held" ] && break; sleep 0.05; done
  tool_input_edit "$TEST_DIR" "/x/one.kt" | "$HOOKS_DIR/track-action.sh" >/dev/null
  [ -f "$TEST_DIR/held" ]
  [ "$(jq '.actions | length' "$TRACKING_FILE")" -eq 1 ]
  hook_input "$TEST_DIR" | "$HOOKS_DIR/session-startup.sh" >/dev/null # its limit is 15 seconds: it does wait
  [ ! -f "$TEST_DIR/held" ]
  wait
}

@test "a broken record is put aside and named, not kept as active forever" {
  for hook in session-startup.sh session-resume.sh session-clear.sh; do
    for content in '{"project":"proj","actions":["done this"' '{"project":"proj"} tail' '{"project":"proj"} {}' '{"project":"proj"} {"project":"proj"}' '[]' '{"project":null}' ' ' ''; do
      rm -f "$TRACKING_DIR"/*
      printf '%s' "$content" > "$TRACKING_FILE"
      result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/$hook")
      [ ! -f "$TRACKING_FILE" ] || return 1
      aside=$(ls "$TRACKING_DIR"/obsidian-tracking.broken.*)
      [ "$(cat "$aside")" = "$content" ] || return 1
      echo "$result" | jq -r .systemMessage | grep -qF "$aside" || return 1
    done
  done
}

@test "a record without read permission is named and stays where it is" {
  create_tracking_file "proj"
  chmod 000 "$TRACKING_FILE"
  [ ! -r "$TRACKING_FILE" ] || skip "root reads everything"
  result=$(hook_input "$TEST_DIR" | "$HOOKS_DIR/session-startup.sh")
  echo "$result" | jq -r .systemMessage | grep -qF "$TRACKING_FILE"
  [ "$(ls -A "$TRACKING_DIR")" = "obsidian-tracking.json" ]
}
