#!/usr/bin/env bats
# Tests for hooks/track-commit.sh (PostToolUse:Bash — git commit tracking)

load helpers

setup() { setup_tracking_dir; }
teardown() { teardown_tracking_dir; }

@test "no tracking file → empty JSON" {
  rm -f "$TRACKING_FILE"
  result=$(tool_input_bash "$TEST_DIR" "git commit -m test" "[main abc1234] test" | "$HOOKS_DIR/track-commit.sh")
  [ "$result" = "{}" ]
}

@test "non-git command → skip" {
  create_tracking_file
  result=$(tool_input_bash "$TEST_DIR" "ls -la" "file1 file2" | "$HOOKS_DIR/track-commit.sh")
  [ "$result" = "{}" ]

  count=$(jq '.actions | length' "$TRACKING_FILE")
  [ "$count" -eq 0 ]
}

@test "npm command → skip" {
  create_tracking_file
  result=$(tool_input_bash "$TEST_DIR" "npm install" "added 100 packages" | "$HOOKS_DIR/track-commit.sh")
  [ "$result" = "{}" ]

  count=$(jq '.actions | length' "$TRACKING_FILE")
  [ "$count" -eq 0 ]
}

@test "git status → skip (not a commit)" {
  create_tracking_file
  result=$(tool_input_bash "$TEST_DIR" "git status" "On branch main" | "$HOOKS_DIR/track-commit.sh")
  [ "$result" = "{}" ]

  count=$(jq '.actions | length' "$TRACKING_FILE")
  [ "$count" -eq 0 ]
}

@test "git commit → extracts hash, adds action and linkedCommits" {
  create_tracking_file
  result=$(tool_input_bash "$TEST_DIR" "git commit -m \"fix bug\"" "[main abc1234] fix bug" | "$HOOKS_DIR/track-commit.sh")
  [ "$result" = "{}" ]

  action=$(jq -r '.actions[0]' "$TRACKING_FILE")
  [[ "$action" == *"💾 commit abc1234"* ]]

  commit=$(jq -r '.linkedCommits[0]' "$TRACKING_FILE")
  [ "$commit" = "abc1234" ]
}

@test "hash printed before the commit line is not taken for the commit" {
  create_tracking_file
  out=$'1234567 previous commit\nPushed deadbeef1\n[main (root-commit) abc1234] fix bug\n 1 file changed'
  tool_input_bash "$TEST_DIR" "git log -1 --oneline && git commit -m x" "$out" | "$HOOKS_DIR/track-commit.sh" >/dev/null

  [ "$(jq -c '.linkedCommits' "$TRACKING_FILE")" = '["abc1234"]' ]
}

@test "every commit of a command is recorded, a traced process is not" {
  create_tracking_file
  out=$'[pid 12345] execve("/usr/bin/git")\n[main abc1234] one\n 1 file changed\n[detached HEAD def56789] two'
  tool_input_bash "$TEST_DIR" "git commit -m one && git commit -m two" "$out" | "$HOOKS_DIR/track-commit.sh" >/dev/null

  [ "$(jq -c '.linkedCommits' "$TRACKING_FILE")" = '["abc1234","def5678"]' ]
  [ "$(jq -c '.actions' "$TRACKING_FILE")" = '["💾 commit abc1234","💾 commit def5678"]' ]
}

@test "other lines in brackets are not commits" {
  create_tracking_file
  out=$'[pid 12345] execve\n[Step 1000] build\n[pid abc1234] a\n[deploy 20261230] done\n[Ann def5678] older commit'
  tool_input_bash "$TEST_DIR" "git commit -m a && ./deploy.sh && git log" "$out" | "$HOOKS_DIR/track-commit.sh" >/dev/null

  [ "$(jq -c '.linkedCommits' "$TRACKING_FILE")" = '["abc1234"]' ]
}

@test "a log between two commits does not hide the second one" {
  create_tracking_file
  out=$'[pid 1234567] execve\n[main abc1234] a\n[Ann abc1234]\n[main def5678] b'
  tool_input_bash "$TEST_DIR" "git commit -m a; git log -1; git commit -m b" "$out" | "$HOOKS_DIR/track-commit.sh" >/dev/null

  [ "$(jq -c '.actions' "$TRACKING_FILE")" = '["💾 commit abc1234","💾 commit def5678"]' ]
}

@test "the words git commit in a message are not a call, a quoted path does not hide one" {
  create_tracking_file
  tool_input_bash "$TEST_DIR" "git commit -m 'fix git commit hook' && ./deploy.sh" $'[main abc1234] a\n[deploy 20261230] done' |
    "$HOOKS_DIR/track-commit.sh" >/dev/null
  [ "$(jq -c '.linkedCommits' "$TRACKING_FILE")" = '["abc1234"]' ]

  create_tracking_file
  tool_input_bash "$TEST_DIR" 'git commit -m a && git -C "/x y" commit -m b' $'[main abc1234] a\n[main abc1234567] a\n[main def5678] b' |
    "$HOOKS_DIR/track-commit.sh" >/dev/null
  [ "$(jq -c '.actions' "$TRACKING_FILE")" = '["💾 commit abc1234","💾 commit def5678"]' ]
}

@test "a call inside quotes is recorded" {
  for command in "bash -c 'cd repo && git commit -m x'" 'out="$(cd x && git commit -m y 2>&1)"; echo "$out"' "echo it\\'s && git commit -m 'a'"; do
    create_tracking_file
    tool_input_bash "$TEST_DIR" "$command" "[main abc1234] m" | "$HOOKS_DIR/track-commit.sh" >/dev/null
    [ "$(jq -c '.linkedCommits' "$TRACKING_FILE")" = '["abc1234"]' ] || return 1
  done
}

@test "git -c ... commit → also detected" {
  create_tracking_file
  result=$(tool_input_bash "$TEST_DIR" "git -c user.name='Test' commit -m 'test'" "[main def5678] test" | "$HOOKS_DIR/track-commit.sh")
  [ "$result" = "{}" ]

  commit=$(jq -r '.linkedCommits[0]' "$TRACKING_FILE")
  [ "$commit" = "def5678" ]
}

@test "long hash → truncated to 7 chars" {
  create_tracking_file
  result=$(tool_input_bash "$TEST_DIR" "git commit -m 'test'" "[main abcdef1234567890abcdef1234567890abcdef12] test" | "$HOOKS_DIR/track-commit.sh")
  [ "$result" = "{}" ]

  commit=$(jq -r '.linkedCommits[0]' "$TRACKING_FILE")
  [ "${#commit}" -eq 7 ]
}

@test "hash shorter than 7 chars (core.abbrev) → tracked" {
  create_tracking_file
  tool_input_bash "$TEST_DIR" "git commit -m 'test'" "[main 2f1c] test" | "$HOOKS_DIR/track-commit.sh" >/dev/null

  [ "$(jq -c '.linkedCommits' "$TRACKING_FILE")" = '["2f1c"]' ]
}

@test "no hash in output → skip" {
  create_tracking_file
  result=$(tool_input_bash "$TEST_DIR" "git commit -m 'test'" "nothing to commit, working tree clean" | "$HOOKS_DIR/track-commit.sh")
  [ "$result" = "{}" ]

  count=$(jq '.actions | length' "$TRACKING_FILE")
  [ "$count" -eq 0 ]
}

@test "duplicate commits are deduplicated in linkedCommits" {
  create_tracking_file
  tool_input_bash "$TEST_DIR" "git commit -m 'first'" "[main abc1234] first" | "$HOOKS_DIR/track-commit.sh" >/dev/null
  tool_input_bash "$TEST_DIR" "git commit -m 'second'" "[main abc1234] second" | "$HOOKS_DIR/track-commit.sh" >/dev/null

  commit_count=$(jq '.linkedCommits | length' "$TRACKING_FILE")
  [ "$commit_count" -eq 1 ]
}

@test "compound command (cd x && git commit) → tracked" {
  create_tracking_file
  tool_input_bash "$TEST_DIR" "cd /some/path && git commit -m 'fix'" "[main abc1234] fix" | "$HOOKS_DIR/track-commit.sh" >/dev/null

  commit=$(jq -r '.linkedCommits[0]' "$TRACKING_FILE")
  [ "$commit" = "abc1234" ]
}

@test "git -C path commit → tracked" {
  create_tracking_file
  tool_input_bash "$TEST_DIR" "git -C /repo commit -m 'fix'" "[main abc1234] fix" | "$HOOKS_DIR/track-commit.sh" >/dev/null

  commit=$(jq -r '.linkedCommits[0]' "$TRACKING_FILE")
  [ "$commit" = "abc1234" ]
}

@test "git -c key=val commit → tracked" {
  create_tracking_file
  tool_input_bash "$TEST_DIR" "git -c user.name=x commit -m 'fix'" "[main abc1234] fix" | "$HOOKS_DIR/track-commit.sh" >/dev/null

  commit=$(jq -r '.linkedCommits[0]' "$TRACKING_FILE")
  [ "$commit" = "abc1234" ]
}

@test "git log | grep commit → skip (not a commit)" {
  create_tracking_file
  result=$(tool_input_bash "$TEST_DIR" "git log --oneline | grep commit" "abc1234 some commit" | "$HOOKS_DIR/track-commit.sh")
  [ "$result" = "{}" ]

  count=$(jq '.actions | length' "$TRACKING_FILE")
  [ "$count" -eq 0 ]
}
