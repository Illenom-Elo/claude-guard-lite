# Claude Guard Lite

**A zero-dependency `PreToolUse` safety hook for Claude Code.** Blocks catastrophic shell commands and
protected-config overwrites before they run - on native Windows, macOS and Linux, with Python 3.9+ and
nothing else (no Node, no WSL, no pip install).

> Free and MIT-licensed. If you want automatic pre-edit snapshots, one-command restore, a decision ledger
> and a native Stop-gate that refuses to finish on failing tests, see [DSHWake Guard Pro](#dshwake-guard-pro).

## Why

Rules written in `CLAUDE.md` are suggestions. During long refactoring sessions a coding agent can still run
`git reset --hard`, `git add .`, `rm -rf ~` or `Remove-Item -Recurse` - or quietly rewrite
`.claude/settings.json` with the `Write` tool. Hooks are code: they run before the tool call and can say no.

## What it blocks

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

Rules live in [`references/guard_rules.json`](references/guard_rules.json) - edit them freely.

## Install

```bash
git clone https://github.com/Illenom-Elo/claude-guard-lite
cd claude-guard-lite

# 1. Preview the merged .claude/settings.json (dry-run is the default)
python scripts/install_hooks.py --project-dir . --dry-run

# 2. Install in warn mode: exit 0 + additionalContext warning (safe first step)
python scripts/install_hooks.py --project-dir . --mode warn --apply

# 3. Switch to strict block mode: exit 2 + permissionDecision "deny"
python scripts/install_hooks.py --project-dir . --mode block --apply

# 4. Remove only the guard's own entries, leaving your other hooks untouched
python scripts/install_hooks.py --project-dir . --uninstall
```

The installer is lossless: it backs up an existing `settings.json` to `settings.json.bak-<timestamp>`,
merges instead of overwriting, and `--uninstall` is idempotent.

It registers two `PreToolUse` entries:

```json
{
  "matcher": "Bash|PowerShell",
  "hooks": [{ "type": "command", "command": "python \".../scripts/command_guard.py\" --mode block" }]
}
```

and the same guard on `Write|Edit|MultiEdit|NotebookEdit`.

## Windows notes

- The hook reads raw bytes from stdin and decodes with a fallback chain:
  `utf-8-sig` -> system preferred encoding -> `gb18030` -> replacement. A BOM or a cp936 payload will not
  silently turn into an empty command.
- `PowerShell` is registered as a first-class tool name next to `Bash`.
- Tested on Windows 11 with Python 3.11; macOS and Linux use the same standard-library APIs.

## Scope and limitations

This is a **defense-in-depth seatbelt**, not an OS sandbox or a tamper-proof vault.

- **Pattern matching, not a shell parser.** Encoded script blocks, variable indirection
  (`Remove-Item $var`), colon-attached parameters (`Set-Content -Path:...`), interpreter one-liners
  (`python -c`, `node -e`), batch wrappers, subshells, symlinks/junctions and 8.3 short names can evade
  the rules. It stops accidents from a cooperative agent; it does not stop an adversary running as your
  OS user.
- **Same-user permissions.** Claude Code runs as you. File attributes and ACLs you set can be reverted by
  the same user. For hard policy enforcement, combine hooks with OS-level isolation (VM, container,
  separate user) and Claude Code's managed settings (`allowManagedHooksOnly`).
- **No rollback in Lite.** Lite blocks and warns; it does not restore files. That is what Pro adds.
- **Claude Code CLI only.** Cursor and other hosts use a different hook JSON contract and are not
  supported.

## Tests

```bash
python -m unittest discover -s tests -v
```

## DSHWake Guard Pro

The commercial edition (single-seat license) adds the layer Lite deliberately leaves out:

| Capability | Lite (MIT) | Pro ($7, launch $6) |
| --- | --- | --- |
| Shell + write-tool guard, installer, BOM/GBK decoding | Yes | Yes |
| Pre-edit and pre-shell per-file snapshots (including `.env`) | - | Yes |
| `restore.py` atomic rollback with pre-restore safety copy | - | Yes |
| `.agent-guard/decisions.jsonl` ledger + `audit_ledger.py` | - | Yes |
| Native `Stop` / `SubagentStop` verification gate (PASS / FAIL / UNKNOWN) | - | Yes |
| Unified installer: `--with-stop-gate --verify-cmd "..."` | - | Yes |

Details and overview: **https://guard.dshwake.ltd**
Direct Pro checkout ($6 launch): **https://l.creem.io/dshwake-github-readme**

## License

MIT - see [LICENSE](LICENSE).
