# Changelog

## 1.0.0 - 2026-12-20

- Initial public MIT release.
- `command_guard.py`: PreToolUse guard for `Bash|PowerShell` and `Write|Edit|MultiEdit|NotebookEdit`.
  - Rules: catastrophic `rm`, `--no-preserve-root`, `del /S /Q`, `Remove-Item -Recurse` on root/profile,
    `shutil.rmtree`, `git reset --hard`, `git push --force`, `git commit -a`, `git clean -f`,
    `git add .|-A|--all`, protected-path delete and protected-path overwrite.
  - Default `warn` mode (exit 0 + `additionalContext`); `--mode block` exits 2 with
    `permissionDecision: "deny"`.
  - Stdin decoding: `utf-8-sig` -> system preferred encoding -> `gb18030` -> replacement.
- `install_hooks.py`: lossless `.claude/settings.json` merge with `--dry-run` default, `.bak-<ts>` backup,
  and idempotent `--uninstall`.
- Tests: 10 unit tests covering rules, BOM, GBK, protected overwrite, installer merge/uninstall.
