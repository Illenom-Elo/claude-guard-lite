---
name: dshwake-guard
description: >-
  DSHWake Guard (Full MIT Edition): zero-dependency Claude Code PreToolUse safety guard,
  automatic Bash/PowerShell and Write/Edit pre-modification file snapshots, one-command
  atomic restore, JSONL decision-ledger auditor, and native Stop/SubagentStop auto-verification
  gate (Python 3.9+, zero third-party packages; Windows/macOS/Linux). 100% MIT open source.
license: MIT
compatibility: Claude Code (Python 3.9+, zero third-party packages; Windows/macOS/Linux UTF-8/GBK safe)
---

# DSHWake Guard (Full MIT Edition — Guard + Undo + Stop-Gate)

**DSHWake Guard** is an independent, 100% MIT-licensed safety hook suite for Claude Code. It combines
three production-tested hook layers into one zero-dependency Python 3.9+ package with a single lossless installer:

1. **Command & Protected-Write Guard (`scripts/command_guard.py`)**
   - Covers `Bash|PowerShell` destructive/history-rewriting commands and blocks
     `Write`/`Edit`/`MultiEdit`/`NotebookEdit` from overwriting protected configs
     (`.claude/settings.json`, `.env`, `.agent-guard`, `.github/workflows`, and the guard scripts themselves).
   - BOM & Windows-encoding tolerant (`utf-8-sig` -> system preferred -> `gb18030` -> replace).
   - Starts in zero-friction **`warn` mode** (`additionalContext` warnings) with
     one-flag upgrade to strict **`block` mode** (`exit 2` + `permissionDecision: "deny"` JSON).
2. **Pre-Edit / Pre-Shell Snapshots & Atomic Restore (`scripts/pre_edit_backup.py`, `scripts/restore.py`, `scripts/audit_ledger.py`)**
   - Automatically snapshots protected configs, dirty git-tracked files, and existing workspace
     files targeted by mutating Bash/PowerShell commands (`rm`, `mv`, `cp`, `>`, `>>`, `sed -i`,
     `tee`, `Remove-Item`, `Set-Content`, `Out-File`, `Clear-Content`, `Add-Content`, `Move-Item`,
     `Copy-Item`).
   - One-command atomic rollback (`restore.py <file> --apply`) with `.pre-restore` safety backup.
   - Real `.agent-guard/decisions.jsonl` ledger + `audit_ledger.py` health & encoding verifier.
3. **Native Stop & SubagentStop Verification Gate (`scripts/stop_gate.py`, `scripts/verify_handoff.py`)**
   - Automatically runs your configured `verify_command` (supports Windows `.cmd`/`.bat` shims
     such as `npm test` via `shutil.which` + COMSPEC, and shell operators `&& | ;`) before Claude
     stops, classifying results strictly into `PASS` / `FAIL` / `UNKNOWN`.
   - `skip_when_git_clean` (default `true`) keeps pure Q&A turns silent.
   - Tracks real `git status/diff` + `last_assistant_message` progress with a `stop_hook_active`
     stall circuit breaker (`max_strikes: 2`) plus a hard `max_total_blocks: 5` cap.

## Quick Setup (30 Seconds)

```bash
# 1. Preview lossless merge (PreToolUse + Stop-Gate)
python scripts/install_hooks.py --project-dir . --mode warn --with-stop-gate --dry-run

# 2. Apply with automatic backup and verification command
python scripts/install_hooks.py --project-dir . --mode warn --with-stop-gate --verify-cmd "python -m unittest discover -s tests" --apply

# 3. Switch PreToolUse to strict exit-2 block mode anytime
python scripts/install_hooks.py --project-dir . --mode block --with-stop-gate --apply

# 4. Restore a modified/deleted file or audit real decisions
python scripts/restore.py path/to/file.py --list
python scripts/restore.py path/to/file.py --apply
python scripts/audit_ledger.py --workspace .

# 5. Cleanly uninstall all DSHWake Guard hooks without touching your own hooks
python scripts/install_hooks.py --project-dir . --uninstall
```

## Security Scope & Honest Limitations

**Supported runtime: Claude Code CLI only.** Cursor, Codex, and other hosts are not supported.

- **Defense-in-depth seatbelt, not an OS sandbox or tamper-proof vault.** Regex and token
  heuristics catch accidental destructive commands from cooperative agents; obfuscated/dynamic
  invocations (`-EncodedCommand`, variable indirection, interpreter one-liners, symlinks/8.3
  names) may evade static checks.
- **Per-file snapshots, not a Git object database.** Pre-shell snapshots cover deterministically
  parsed workspace file paths; arbitrary build scripts (`npm run`, `python script.py`) and files
  outside the workspace are not statically predictable.
- **Stop-Gate scope.** Evaluates the exit code of your configured `verify_command` when the
  worktree has real changes outside `.claude/` and `.agent-guard/`.

## Self-Tests

```bash
python -m unittest discover -s tests -v
```

See `LICENSE` (MIT), `references/guard_rules.json`, `references/before-after-examples.md`,
`references/stop-gate-protocol.md`, and `references/stop-gate-config.example.json`.
