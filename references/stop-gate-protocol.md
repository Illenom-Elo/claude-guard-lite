# Claude Stop-Gate Protocol (`Stop` & `SubagentStop`)

## Native Claude Code Input (Binary UTF-8 `stdin`)

```json
{
  "session_id": "abc-123",
  "cwd": "/path/to/repo",
  "transcript_path": "/path/to/transcript.jsonl",
  "hook_event_name": "Stop",
  "stop_hook_active": false,
  "last_assistant_message": "Updated handlers and ran unit tests."
}
```

## Native Claude Code Output (`stdout`, always `exit 0`)

- **Allow stop**: `{}`
- **Block stop (request fix)**:
  ```json
  {"decision": "block", "reason": "FAIL (rc=1): AssertionError in test_auth.py. Fix and re-run."}
  ```

## Progress Fingerprinting & Infinite-Loop Protection

1. `workspace_fingerprint(cwd)` hashes `git status --porcelain` + `git diff` (with a safe
   file-mtime fallback outside git repos).
2. Combined progress fingerprint = `sha256(workspace_fingerprint | normalized_last_assistant_message)`.
3. When `stop_hook_active` is `true` and the combined fingerprint is identical to the previous
   blocked check, `strike_count` increments.
4. Reaching `max_strikes` (default `2`) trips the stall circuit breaker and returns `{}` so
   Claude Code exits cleanly and hands control back to the human instead of looping forever.

## Tri-State Verification (`PASS` / `FAIL` / `UNKNOWN`)

- `PASS`: `verify_command` exited `0` -> returns `{}` immediately.
- `FAIL`: `verify_command` exited non-zero -> blocks with a concise 1-line tail unless the
  stall circuit breaker trips.
- `UNKNOWN`: Command timed out, executable not found, or no command configured -> never
  coerced to `PASS`; logged explicitly in `.claude/stop-gate-state/<session_id>.json`.
