#!/usr/bin/env python3
"""Lossless, idempotent Claude Code hook installer & uninstaller for Claude Guard Lite (MIT)."""
from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import shutil
import sys
import tempfile
from typing import Any

SKILL_ROOT = pathlib.Path(__file__).resolve().parent.parent
OWN_MARKER = "command_guard.py"


def _is_own_entry(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    hooks = entry.get("hooks")
    if not isinstance(hooks, list) or not hooks:
        return False
    return all(isinstance(h, dict) and OWN_MARKER in str(h.get("command", "")) for h in hooks)


def build_claude_entries(skill_root: pathlib.Path, mode: str = "warn") -> list[dict[str, Any]]:
    cmd_guard = (skill_root / "scripts" / "command_guard.py").as_posix()
    return [
        {
            "matcher": "Bash|PowerShell",
            "hooks": [{"type": "command", "command": f'python "{cmd_guard}" --mode {mode}'}],
        },
        {
            "matcher": "Write|Edit|MultiEdit|NotebookEdit",
            "hooks": [{"type": "command", "command": f'python "{cmd_guard}" --mode {mode}'}],
        },
    ]


def merge_claude_settings(existing: dict[str, Any], skill_root: pathlib.Path, mode: str = "warn") -> dict[str, Any]:
    merged = json.loads(json.dumps(existing)) if existing else {}
    hooks_obj = merged.setdefault("hooks", {})
    if not isinstance(hooks_obj, dict):
        hooks_obj = {}
        merged["hooks"] = hooks_obj
    current = hooks_obj.get("PreToolUse")
    if not isinstance(current, list):
        current = []
    preserved = [e for e in current if not _is_own_entry(e)]
    hooks_obj["PreToolUse"] = preserved + build_claude_entries(skill_root, mode=mode)
    return merged


def uninstall_claude_settings(existing: dict[str, Any]) -> tuple[dict[str, Any], int]:
    if not existing:
        return {}, 0
    merged = json.loads(json.dumps(existing))
    hooks_obj = merged.get("hooks")
    if not isinstance(hooks_obj, dict):
        return merged, 0
    current = hooks_obj.get("PreToolUse")
    if not isinstance(current, list):
        return merged, 0
    preserved = [e for e in current if not _is_own_entry(e)]
    removed = len(current) - len(preserved)
    hooks_obj["PreToolUse"] = preserved
    return merged, removed


def _atomic_write_json(dest: pathlib.Path, data: dict[str, Any]) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".tmp-lite-", suffix=".json", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, dest)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _backup_existing(dest: pathlib.Path) -> str | None:
    if not dest.is_file():
        return None
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    bak = dest.with_name(f"{dest.name}.bak-{stamp}")
    idx = 2
    while bak.exists():
        bak = dest.with_name(f"{dest.name}.bak-{stamp}-{idx}")
        idx += 1
    shutil.copy2(dest, bak)
    return str(bak)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Install or uninstall Claude Guard Lite hooks losslessly.")
    ap.add_argument("--mode", choices=["warn", "block"], default="warn", help="Guard mode (default: warn)")
    ap.add_argument("--project-dir", default=".")
    ap.add_argument("--dry-run", action="store_true", help="Preview merged JSON without writing (default)")
    ap.add_argument("--apply", action="store_true", help="Backup and losslessly merge into .claude/settings.json")
    ap.add_argument("--uninstall", action="store_true", help="Idempotently remove only Claude Guard Lite hooks")
    args = ap.parse_args(argv)

    proj = pathlib.Path(args.project_dir).resolve()
    dest = proj / ".claude" / "settings.json"
    existing = json.loads(dest.read_text(encoding="utf-8")) if dest.is_file() else {}

    if args.uninstall:
        updated, removed = uninstall_claude_settings(existing)
        bak = _backup_existing(dest) if (dest.is_file() and removed > 0) else None
        if dest.is_file() and removed > 0:
            _atomic_write_json(dest, updated)
        print(json.dumps({"action": "uninstall", "target": str(dest), "removed": removed, "backup": bak}, indent=2))
        return 0

    merged = merge_claude_settings(existing, SKILL_ROOT, mode=args.mode)
    if not args.apply:
        print(f"# DRY-RUN target: {dest} (mode={args.mode})")
        print(json.dumps(merged, indent=2))
        return 0

    bak = _backup_existing(dest)
    _atomic_write_json(dest, merged)
    print(json.dumps({"action": "apply", "target": str(dest), "mode": args.mode, "backup": bak}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
