# DSHWake Guard (Full MIT Edition)

**100% free & MIT-licensed zero-dependency safety hooks, pre-edit snapshots, atomic restore, decision ledger, and native Stop verification gate for Claude Code** — on native Windows, macOS, and Linux, using Python 3.9+ standard library only (no Node, no WSL, no `pip install`).

> **v2.0.0 Update (2026-12-28):** All previously commercial modules — automatic pre-edit/pre-shell snapshots (`pre_edit_backup.py`), one-command atomic rollback (`restore.py`), JSONL decision ledger + auditor (`ledger.py`, `audit_ledger.py`), and native `Stop`/`SubagentStop` verification gate (`stop_gate.py`, `verify_handoff.py`) — are now **100% open source under the MIT License** in this repository.

Project page: **https://guard.dshwake.ltd**

## Why

Rules written in `CLAUDE.md` are suggestions. During long refactoring sessions a coding agent can still run `git reset --hard`, `git add .`, `rm -rf ~`, or `Remove-Item -Recurse` — or quietly rewrite `.claude/settings.json` with the `Write` tool. Hooks are code: they run before the tool call and before the turn finishes.

## Three Layers, One Lossless Installer

1. **PreToolUse Guard (`scripts/command_guard.py`)**
   - Blocks or warns on catastrophic POSIX/Windows/PowerShell deletes, history-rewriting git commands, wildcard staging, and `Write`/`Edit`/`MultiEdit`/`NotebookEdit` overwrites targeting `.git`, `.env`, `.claude/settings.json`, `.github/workflows`, `config/secrets`, or the guard scripts themselves.
   - Rules live in [`references/guard_rules.json`](references/guard_rules.json) — edit them freely.
2. **Pre-Edit / Pre-Shell Snapshots, Atomic Restore & Ledger (`scripts/pre_edit_backup.py`, `scripts/restore.py`, `scripts/ledger.py`, `scripts/audit_ledger.py`)**
   - Snapshots protected configs, dirty git-tracked files, and deterministically parsed targets of mutating Bash/PowerShell commands (`rm`, `mv`, `cp`, `>`, `>>`, `sed -i`, `tee`, `Remove-Item`, `Set-Content`, `Out-File`, `Clear-Content`, `Add-Content`, `Move-Item`, `Copy-Item`).
   - Restores any snapshotted file atomically via `restore.py` while keeping a `.pre-restore` safety copy.
   - Logs every `allow` / `warn` / `deny` decision to `.agent-guard/decisions.jsonl` and audits hook health with `audit_ledger.py`.
3. **Native Stop / SubagentStop Verification Gate (`scripts/stop_gate.py`, `scripts/verify_handoff.py`)**
   - Runs your configured `verify_command` before a turn finishes and classifies output strictly as `PASS` / `FAIL` / `UNKNOWN` (supports Windows `.cmd`/`.bat` shims like `npm test` via `shutil.which` + COMSPEC).
   - `skip_when_git_clean` (default `true`) keeps pure Q&A turns silent; includes a `stop_hook_active` stall circuit breaker (`max_strikes: 2`) and a hard per-session `max_total_blocks: 5` cap.

## What `command_guard.py` Catches

| Rule id | Catches |
| --- | --- |
| `catastrophic-posix-rm` | `rm -rf /`, `rm -rf ~`, `rm -rf *`, `rm -rf $HOME` |
| `catastrophic-rm-no-preserve-root` | `rm ... --no-preserve-root` |
| `windows-silent-recursive-del` | `del /S /Q`, `rmdir /s /q` |
| `powershell-recursive-root-remove` | `Remove-Item -Recurse` targeting a drive root or profile |
| `python-shutil-rmtree` | `python -c "shutil.rmtree(...)"` |
| `git-wildcard-add` | `git add .`, `git add -A`, `git add --all` (quote-aware; `git add .env.example` still allowed) |
| `git-reset-hard` | `git reset --hard` |
| `git-force-push` | `git push --force` / `-f` |
| `git-commit-all` | `git commit -a` |
| `git-clean-force` | `git clean -fd` |
| `protected-path-delete` | deleting `.git`, `.env`, `.claude/settings.json`, `config/secrets`, `.github/workflows` |
| `protected-path-overwrite` | `Write` / `Edit` / `MultiEdit` / `NotebookEdit` into a protected path or the guard scripts themselves |

## Quick Install (30 Seconds)

```bash
git clone https://github.com/Illenom-Elo/claude-guard-lite
cd claude-guard-lite

# 1. Preview the merged .claude/settings.json (dry-run is the default)
python scripts/install_hooks.py --project-dir . --mode warn --with-stop-gate --dry-run

# 2. Install in warn mode + Stop verification gate (automatic .bak backup)
python scripts/install_hooks.py --project-dir . --mode warn --with-stop-gate --verify-cmd "python -m unittest discover -s tests" --apply

# 3. Switch PreToolUse to strict block mode (exit 2 + permissionDecision "deny")
python scripts/install_hooks.py --project-dir . --mode block --with-stop-gate --apply

# 4. List/restore a snapshotted file or audit the decision ledger
python scripts/restore.py path/to/file.py --list
python scripts/restore.py path/to/file.py --apply
python scripts/audit_ledger.py --workspace .

# 5. Cleanly uninstall only DSHWake Guard entries, leaving your other hooks untouched
python scripts/install_hooks.py --project-dir . --uninstall
```

The installer is lossless: it backs up an existing `.claude/settings.json` to `settings.json.bak-<timestamp>`, merges instead of overwriting, and `--uninstall` is idempotent.

## Windows Notes

- Hook stdin is read as raw bytes and decoded with a fallback chain: `utf-8-sig` -> system preferred encoding -> `gb18030` -> replacement. A UTF-8 BOM or cp936/GBK payload will not silently turn into an empty fail-open command.
- `PowerShell` is registered as a first-class tool matcher alongside `Bash` (`Bash|PowerShell`).
- Windows `.cmd`/`.bat` shims (such as `npm test`) are resolved cleanly in `stop_gate.py`.
- Tested on Windows 11 with Python 3.11; macOS and Linux use the same standard-library APIs.

## Scope and Limitations

This is a **defense-in-depth seatbelt**, not an OS sandbox or a tamper-proof vault.

- **Pattern matching, not a shell parser.** Encoded script blocks, variable indirection (`Remove-Item $var`), colon-attached parameters (`Set-Content -Path:...`), interpreter one-liners (`python -c`, `node -e`), batch wrappers, subshells, symlinks/junctions, and 8.3 short names can evade static rules. It catches accidents from cooperative agents, not an adversary running as your OS user.
- **Per-file snapshots, not a Git object store.** Snapshots cover protected configs, dirty tracked files, and explicitly parsed targets of mutating commands. Files touched by arbitrary build scripts (`npm run`, `python build.py`) are not statically predictable.
- **Same-user permissions.** Claude Code runs as you. For hard policy enforcement, combine hooks with OS-level isolation (VM, container, separate user) and Claude Code's managed settings (`allowManagedHooksOnly`).
- **Claude Code CLI only.** Cursor and other hosts use a different hook JSON contract and are not supported.

## Tests (31 Unit Tests)

```bash
python -m unittest discover -s tests -v
```

## License & Affiliation

MIT License — see [LICENSE](LICENSE).

DSHWake Guard is an independent utility by DSHWake and is not affiliated with or endorsed by Anthropic. Claude Code is a trademark of Anthropic, PBC.
