---
name: claude-guard-lite
description: >-
  Open-source (MIT) lightweight PreToolUse command and protected-file write guard for
  Claude Code (Python 3.9+, zero third-party packages; Windows/macOS/Linux). Blocks
  catastrophic shell/PowerShell deletes, unsafe git history rewrites, wildcard staging,
  and protected config overwrites with BOM/GBK-safe stdin decoding and lossless hook setup.
license: MIT
compatibility: Claude Code (Python 3.9+, zero third-party packages; Windows/macOS/Linux UTF-8/GBK safe)
---

# Claude Guard Lite (MIT Open-Source Edition)

**Claude Guard Lite** is a zero-dependency MIT-licensed `PreToolUse` seatbelt for **Claude Code**.
It focuses strictly on preventing accidental catastrophic commands and protected-config overwrites:

- **`scripts/command_guard.py`**: Evaluates `Bash|PowerShell` commands and `Write`/`Edit`/`MultiEdit`/`NotebookEdit`
  targets against `references/guard_rules.json`. Decodes binary stdin with BOM & Windows fallback
  (`utf-8-sig` -> preferred -> `gb18030` -> replace).
  - Default **`warn`** mode (`exit 0` + `additionalContext` warning).
  - Strict **`block`** mode (`--mode block`, `exit 2` + `permissionDecision: "deny"` JSON).
- **`scripts/install_hooks.py`**: Lossless `.claude/settings.json` installer with `--dry-run`,
  automatic `.bak` backup, lossless merge, and idempotent `--uninstall`.

## Quick Start

```bash
python scripts/install_hooks.py --project-dir . --dry-run
python scripts/install_hooks.py --project-dir . --mode warn --apply
python scripts/install_hooks.py --project-dir . --mode block --apply
python -m unittest discover -s tests -v
```

## Need Automatic Pre-Edit Undo, Ledger Auditing & Stop-Gate Verification?

Upgrade to **Claude Guard Pro** (single-seat commercial license) for:
- Automatic pre-edit & pre-shell per-file snapshots + one-command `restore.py` rollback
- Persistent `.agent-guard/decisions.jsonl` ledger + `audit_ledger.py`
- Native Claude Code `Stop` / `SubagentStop` auto-verification gate (`skip_when_git_clean`,
  `stop_hook_active` anti-loop circuit breaker, Windows `npm test` support)
