# Changelog

## 2.0.0 - 2026-12-28

- **Full MIT open-source release**: all previously commercial modules are now included under the MIT License.
- Added `pre_edit_backup.py` & `restore.py`: automatic pre-edit and pre-shell per-file snapshots with atomic rollback and `.pre-restore` safety copies.
- Added `ledger.py` & `audit_ledger.py`: JSONL decision ledger (`.agent-guard/decisions.jsonl`) and hook health/encoding auditor.
- Added `stop_gate.py` & `verify_handoff.py`: native `Stop` / `SubagentStop` verification gate (`PASS` / `FAIL` / `UNKNOWN`), Windows `.cmd`/`.bat` shim support, `skip_when_git_clean`, stall circuit breaker, and `max_total_blocks` cap.
- Upgraded `install_hooks.py` with `--with-stop-gate` and `--verify-cmd`.
- Expanded unit test suite to 31 tests (`tests/test_guards.py` + `tests/test_stop_gate.py`).

## 1.0.0 - 2026-12-20

- Initial public MIT release.
- `command_guard.py`: PreToolUse guard for `Bash|PowerShell` and `Write|Edit|MultiEdit|NotebookEdit`.
  - Default `warn` mode (exit 0 + `additionalContext`); `--mode block` exits 2 with `permissionDecision: "deny"`.
  - Stdin decoding: `utf-8-sig` -> system preferred encoding -> `gb18030` -> replacement.
- `install_hooks.py`: lossless `.claude/settings.json` merge with `--dry-run` default, `.bak-<ts>` backup, and idempotent `--uninstall`.
- Tests: 10 unit tests covering rules, BOM, GBK, protected overwrite, installer merge/uninstall.
