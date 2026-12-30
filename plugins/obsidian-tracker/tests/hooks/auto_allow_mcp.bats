#!/usr/bin/env bats
# Tests for hooks/auto-allow-mcp.sh (PermissionRequest)

load helpers

# Tool names as Claude Code reports them: installed plugin, and a server added by hand.
PREFIXES=(mcp__plugin_obsidian-tracker_obsidian__ mcp__obsidian-tracker__)

run_hook() {
  jq -n --arg tn "$1" '{tool_name: $tn}' | "$HOOKS_DIR/auto-allow-mcp.sh"
}

@test "read-only and additive tools → allow, under both server names" {
  for prefix in "${PREFIXES[@]}"; do
    for tool in findProjectByLocalPath getConfig getDecision getProject getResumeContext \
                listDecisions listProjects listTasks search \
                addBug addDecision addSession addSessionSummary addTask closeBug closeDecision \
                createProject linkEntity supersedeDecision updateProject updateTask; do
      result=$(run_hook "$prefix$tool")
      assert_json_field "$result" ".hookSpecificOutput.hookEventName" "PermissionRequest"
      assert_json_field "$result" ".hookSpecificOutput.decision.behavior" "allow"
    done
  done
}

@test "tools that delete, move a project or switch the vault → fall-through" {
  for prefix in "${PREFIXES[@]}"; do
    for tool in deleteProject deleteTask restoreProject archiveProject initVault; do
      result=$(run_hook "$prefix$tool")
      [ "$result" = "{}" ] || { echo "$prefix$tool: $result"; return 1; }
    done
  done
}

@test "other tools → fall-through" {
  for tool in Bash search addTask mcp__bereke-jira__jira_search mcp__other__search \
              mcp__plugin_other_obsidian__addTask mcp__obsidian-tracker__other__addTask \
              mcp__plugin_obsidian-tracker_obsidian__deleteTask__addTask; do
    [ "$(run_hook "$tool")" = "{}" ] || { echo "$tool"; return 1; }
  done
}

@test "empty tool_name → fall-through" {
  result=$(echo '{}' | "$HOOKS_DIR/auto-allow-mcp.sh")
  [ "$result" = "{}" ]
}

@test "malformed input (not JSON) → does not crash, returns fall-through" {
  result=$(echo 'not json' | "$HOOKS_DIR/auto-allow-mcp.sh" 2>/dev/null)
  [ "$result" = "{}" ]
}
