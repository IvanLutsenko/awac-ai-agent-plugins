#!/bin/bash
# PermissionRequest — auto-allow obsidian-tracker MCP tools (read-only + additive).
# Not auto-allowed, they fall through to the default permission flow:
#   deleteProject, deleteTask       — destroy notes
#   archiveProject, restoreProject  — move a whole project; a nested one does not return to its parent
#   initVault                       — switches the vault for every running session
#
# To block a tool per-user, add it to "deny" in ~/.claude/settings.json:
#   { "permissions": { "deny": ["mcp__plugin_obsidian-tracker_obsidian__addTask"] } }

INPUT=$(cat)
TOOL_NAME=$(echo "$INPUT" | jq -r '.tool_name // empty')

# Installed plugin → mcp__plugin_<plugin>_<server>__*; server added by hand → mcp__<server>__*
case "$TOOL_NAME" in
  mcp__plugin_obsidian-tracker_obsidian__*) TOOL="${TOOL_NAME#mcp__plugin_obsidian-tracker_obsidian__}" ;;
  mcp__obsidian-tracker__*) TOOL="${TOOL_NAME#mcp__obsidian-tracker__}" ;;
  *) TOOL="" ;;
esac

case "$TOOL" in
  findProjectByLocalPath | getConfig | getDecision | getProject | getResumeContext \
  | listDecisions | listProjects | listTasks | search \
  | addBug | addDecision | addSession | addSessionSummary | addTask \
  | closeBug | closeDecision | createProject | linkEntity | supersedeDecision \
  | updateProject | updateTask)
    cat <<'EOF'
{
  "hookSpecificOutput": {
    "hookEventName": "PermissionRequest",
    "decision": {
      "behavior": "allow"
    }
  }
}
EOF
    exit 0
    ;;
esac

# Not in our list — fall through to default permission flow.
echo '{}'
exit 0
