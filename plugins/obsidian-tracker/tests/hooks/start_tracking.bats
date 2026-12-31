#!/usr/bin/env bats
# Tests for scripts/start-tracking.sh

load helpers

setup() {
  TEST_DIR="$(mktemp -d)"
  cd "$TEST_DIR"
}

teardown() {
  cd /
  [ -n "$TEST_DIR" ] && rm -rf "$TEST_DIR"
}

@test "creates .claude/obsidian-tracking.json" {
  "$SCRIPTS_DIR/start-tracking.sh" "my-project"
  [ -f ".claude/obsidian-tracking.json" ]
}

@test "JSON has correct project name" {
  "$SCRIPTS_DIR/start-tracking.sh" "my-project"
  project=$(jq -r '.project' .claude/obsidian-tracking.json)
  [ "$project" = "my-project" ]
}

@test "goal is set when provided" {
  "$SCRIPTS_DIR/start-tracking.sh" "proj" "fix stuff"
  goal=$(jq -r '.goal' .claude/obsidian-tracking.json)
  [ "$goal" = "fix stuff" ]
}

@test "empty goal when not provided" {
  "$SCRIPTS_DIR/start-tracking.sh" "proj"
  goal=$(jq -r '.goal' .claude/obsidian-tracking.json)
  [ "$goal" = "" ]
}

@test "startedAt is a valid ISO timestamp" {
  "$SCRIPTS_DIR/start-tracking.sh" "proj"
  ts=$(jq -r '.startedAt' .claude/obsidian-tracking.json)
  # Should match ISO 8601 format: YYYY-MM-DDTHH:MM:SSZ
  [[ "$ts" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$ ]]
}

@test "actions array is empty by default" {
  "$SCRIPTS_DIR/start-tracking.sh" "proj"
  count=$(jq '.actions | length' .claude/obsidian-tracking.json)
  [ "$count" -eq 0 ]
}

@test "actions are passed as extra arguments" {
  "$SCRIPTS_DIR/start-tracking.sh" "proj" "goal" "action1" "action2"
  count=$(jq '.actions | length' .claude/obsidian-tracking.json)
  [ "$count" -eq 2 ]
  first=$(jq -r '.actions[0]' .claude/obsidian-tracking.json)
  [ "$first" = "action1" ]
}

@test "output contains tracking started message" {
  result=$("$SCRIPTS_DIR/start-tracking.sh" "proj" "goal")
  [[ "$result" == *"Tracking started"* ]] || return 1
  [[ "$result" == *"proj"* ]]
}

@test "no argument → exits with error" {
  run "$SCRIPTS_DIR/start-tracking.sh"
  [ "$status" -ne 0 ]
}

@test "project with spaces in name" {
  "$SCRIPTS_DIR/start-tracking.sh" "my project" "some goal"
  project=$(jq -r '.project' .claude/obsidian-tracking.json)
  [ "$project" = "my project" ]
}

@test "quotes and backslashes produce valid JSON" {
  "$SCRIPTS_DIR/start-tracking.sh" 'my "project"\path' 'fix "quoted"\goal' 'action "one"' 'action\two'

  jq -e . .claude/obsidian-tracking.json >/dev/null
  [ "$(jq -r '.project' .claude/obsidian-tracking.json)" = 'my "project"\path' ]
  [ "$(jq -r '.goal' .claude/obsidian-tracking.json)" = 'fix "quoted"\goal' ]
  [ "$(jq -r '.actions[0]' .claude/obsidian-tracking.json)" = 'action "one"' ]
  [ "$(jq -r '.actions[1]' .claude/obsidian-tracking.json)" = 'action\two' ]
}

@test "records the Claude process as the owner, or nobody when it is unknown" {
  cd "$TEST_DIR"
  CLAUDE_PID=4242 "$SCRIPTS_DIR/start-tracking.sh" "p" >/dev/null
  [ "$(jq -c .pid .claude/obsidian-tracking.json)" = "4242" ]
  rm .claude/obsidian-tracking.json
  "$SCRIPTS_DIR/start-tracking.sh" "p" >/dev/null
  [ "$(jq -c 'has("pid")' .claude/obsidian-tracking.json)" = "false" ]
}

@test "the record of a running session and its own are kept" {
  "$SCRIPTS_DIR/start-tracking.sh" "first" "goal" "done this" >/dev/null
  TRACKING_FILE=.claude/obsidian-tracking.json
  for owner in 1 $$; do
    set_owner "$owner"
    before=$(cat "$TRACKING_FILE")
    result=$(CLAUDE_PID=$$ "$SCRIPTS_DIR/start-tracking.sh" "second")
    [ "$(cat "$TRACKING_FILE")" = "$before" ] || return 1
    echo "$result" | grep -q "already active: project=first" || return 1
  done
}

@test "the record of a finished session is saved before a new one starts" {
  setup_vault
  TRACKING_FILE=.claude/obsidian-tracking.json
  sleep 0 & finished=$!
  wait "$finished"

  "$SCRIPTS_DIR/start-tracking.sh" "first" "goal" "done this" >/dev/null
  set_owner "$finished"
  before=$(cat "$TRACKING_FILE")
  result=$("$SCRIPTS_DIR/start-tracking.sh" "second") # "first" is not in the vault
  [ "$(cat "$TRACKING_FILE")" = "$before" ]
  echo "$result" | grep -q "was not saved"

  setup_vault_project "first"
  CLAUDE_PID=$$ "$SCRIPTS_DIR/start-tracking.sh" "second" | grep -q "Tracking started"
  [ "$(jq -r '"\(.project) \(.pid)"' "$TRACKING_FILE")" = "second $$" ]
  grep -q "done this" "$VAULT_DIR/first/Sessions/Session - "*.md
  teardown_vault
}

@test "a record that cannot be read is not replaced" {
  "$SCRIPTS_DIR/start-tracking.sh" "first" >/dev/null
  chmod 000 .claude/obsidian-tracking.json
  [ ! -r .claude/obsidian-tracking.json ] || skip "root reads everything"
  run "$SCRIPTS_DIR/start-tracking.sh" "second"
  [ "$status" -eq 1 ]
  chmod 600 .claude/obsidian-tracking.json
  [ "$(jq -r .project .claude/obsidian-tracking.json)" = "first" ]
}

@test "an empty or broken file is not a record" {
  mkdir -p .claude
  for content in '' ' ' '{' '[]' '{"project":null}'; do
    printf '%s' "$content" > .claude/obsidian-tracking.json
    "$SCRIPTS_DIR/start-tracking.sh" "second" >/dev/null
    [ "$(jq -r .project .claude/obsidian-tracking.json)" = "second" ] || return 1
    # what was in it is put aside
    [ -z "$content" ] || [ "$(cat .claude/obsidian-tracking.broken.*)" = "$content" ] || return 1
    rm -f .claude/obsidian-tracking.broken.*
  done
  [ "$(ls -A .claude)" = "obsidian-tracking.json" ]
}
