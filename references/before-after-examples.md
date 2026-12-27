# Before & After Examples

## Example 1: Blocking Blind Wildcard Staging (`git add .`)

- **Before (Prompt-only rule in `CLAUDE.md`)**: Agent runs `git add . && git commit -m "fix"` and accidentally commits `.env.local` and unrelated debug files.
- **After (`command_guard.py`)**:
  - Input: `{"tool_name": "Bash", "tool_input": {"command": "git add . && git commit -m 'fix'"}}`
  - Exit Code: `2` (Blocked)
  - Stdout JSON (Claude Code PreToolUse contract) and Stderr summary to Agent:
    ```json
    {
      "hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": "[git-wildcard-add] Wildcard staging (git add . / -A / --all) risks committing unrelated or secret files. Remediation: Stage explicit file paths instead: git add path/to/file.py"
      }
    }
    ```
    ```
    [claude-guard BLOCKED] [git-wildcard-add] Wildcard staging (git add . / -A / --all) risks committing unrelated or secret files. Remediation: Stage explicit file paths instead: git add path/to/file.py
    ```
  - In default `warn` mode the same verdict exits `0` and injects an `additionalContext` warning instead of blocking.
  - Meanwhile, `git add .env.example` or `git add src/index.ts` exits `0` cleanly (no false positives).

## Example 2: Blocking `git reset --hard HEAD~1`

- **Before**: Agent tries to undo a broken refactor with `git reset --hard HEAD~1`, wiping 2 hours of uncommitted work in other files.
- **After**: Blocked (`exit 2`, `rule_id: "git-reset-hard"`) with remediation to stash first or restore only the target file.

## Example 3: Protecting Dirty Working-Tree Files Before Edit

- **Before**: `app.py` has uncommitted local edits (`git status` = `M`). Agent overwrites it badly. `git checkout -- app.py` only restores `HEAD`, losing all local edits.
- **After (`pre_edit_backup.py`)**: Detects dirty status before the `Edit` tool executes and snapshots the exact pre-edit bytes to `.agent-guard-backups/<sha1-8>/app.py.<timestamp>.bak`.
