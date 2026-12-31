#!/usr/bin/env bats
# A tracking record that cannot be read (hooks/broken-tracking.sh)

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

@test "a good record is not broken: exit 1, no message, nothing moved" {
  create_tracking_file "proj"
  before=$(cat "$TRACKING_FILE")
  run "$HOOKS_DIR/broken-tracking.sh" "$TRACKING_FILE"
  [ "$status" -eq 1 ]
  [ -z "$output" ]
  [ "$(cat "$TRACKING_FILE")" = "$before" ]
  [ "$(ls -A "$TRACKING_DIR")" = "obsidian-tracking.json" ]
}

@test "no record: exit 1, no message" {
  run "$HOOKS_DIR/broken-tracking.sh" "$TRACKING_FILE"
  [ "$status" -eq 1 ]
  [ -z "$output" ]
}
