#!/usr/bin/env python3
"""Unified, lossless, idempotent hook installer & uninstaller for Claude Guard Pro.

Manages Claude Code hooks in .claude/settings.json:
  - PreToolUse (Bash|PowerShell + Write|Edit|MultiEdit|NotebookEdit):
    command_guard.py + pre_edit_backup.py
  - Optional --with-stop-gate (Stop, plus --include-subagent-stop for SubagentStop):
    stop_gate.py + optional --verify-cmd to write .claude/stop-gate.json

Safety guarantees:
  - Default --dry-run (writes zero bytes unless --apply or --uninstall is passed)
  - Automatic timestamped .bak backup before modifying any existing settings.json
  - Lossless merge: preserves every pre-existing user hook entry across all events
  - Idempotent --uninstall: removes only Claude Guard Pro entries cleanly
"""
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
OWN_SCRIPT_MARKERS = ("command_guard.py", "pre_edit_backup.py", "stop_gate.py")


def _is_own_command(cmd: str) -> bool:
    return any(marker in str(cmd) for marker in OWN_SCRIPT_MARKERS)


def _is_own_claude_entry(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    hooks = entry.get("hooks")
    if not isinstance(hooks, list) or not hooks:
        return False
    return all(isinstance(h, dict) and _is_own_command(h.get("command", "")) for h in hooks)


def build_claude_entries(skill_root: pathlib.Path, mode: str = "warn") -> list[dict[str, Any]]:
    cmd_guard = (skill_root / "scripts" / "command_guard.py").as_posix()
    bak_guard = (skill_root / "scripts" / "pre_edit_backup.py").as_posix()
    return [
        {
            "matcher": "Bash|PowerShell",
            "hooks": [
                {"type": "command", "command": f'python "{bak_guard}"'},
                {"type": "command", "command": f'python "{cmd_guard}" --mode {mode}'},
            ],
        },
        {
            "matcher": "Write|Edit|MultiEdit|NotebookEdit",
            "hooks": [
                {"type": "command", "command": f'python "{cmd_guard}" --mode {mode}'},
                {"type": "command", "command": f'python "{bak_guard}"'},
            ],
        },
    ]


def build_stop_entry(skill_root: pathlib.Path) -> dict[str, Any]:
    stop_script = (skill_root / "scripts" / "stop_gate.py").as_posix()
    return {"hooks": [{"type": "command", "command": f'python "{stop_script}"'}]}


def merge_claude_settings(
    existing: dict[str, Any],
    skill_root: pathlib.Path,
    mode: str = "warn",
    *,
    with_stop_gate: bool = False,
    include_subagent_stop: bool = False,
) -> dict[str, Any]:
    merged = json.loads(json.dumps(existing)) if existing else {}
    hooks_obj = merged.setdefault("hooks", {})
    if not isinstance(hooks_obj, dict):
        hooks_obj = {}
        merged["hooks"] = hooks_obj

    current_pre = hooks_obj.get("PreToolUse")
    if not isinstance(current_pre, list):
        current_pre = []
    preserved_pre = [e for e in current_pre if not _is_own_claude_entry(e)]
    hooks_obj["PreToolUse"] = preserved_pre + build_claude_entries(skill_root, mode=mode)

    if with_stop_gate:
        events = ["Stop", "SubagentStop"] if include_subagent_stop else ["Stop"]
        for ev in events:
            current_ev = hooks_obj.get(ev)
            if not isinstance(current_ev, list):
                current_ev = []
            preserved_ev = [e for e in current_ev if not _is_own_claude_entry(e)]
            hooks_obj[ev] = preserved_ev + [build_stop_entry(skill_root)]

    return merged


def uninstall_claude_settings(existing: dict[str, Any]) -> tuple[dict[str, Any], int]:
    if not existing:
        return {}, 0
    merged = json.loads(json.dumps(existing))
    hooks_obj = merged.get("hooks")
    if not isinstance(hooks_obj, dict):
        return merged, 0
    removed = 0
    for ev in ("PreToolUse", "Stop", "SubagentStop"):
        current = hooks_obj.get(ev)
        if isinstance(current, list):
            preserved = [e for e in current if not _is_own_claude_entry(e)]
            removed += len(current) - len(preserved)
            hooks_obj[ev] = preserved
    return merged, removed


def _atomic_write_json(dest: pathlib.Path, data: dict[str, Any]) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".tmp-hooks-", suffix=".json", dir=str(dest.parent))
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
    ap = argparse.ArgumentParser(description="Install or uninstall Claude Guard Pro hooks losslessly.")
    ap.add_argument(
        "--target",
        choices=["claude"],
        default="claude",
        help="Target is 'claude' (.claude/settings.json). Other hosts are not supported.",
    )
    ap.add_argument("--mode", choices=["warn", "block"], default="warn", help="PreToolUse guard mode (default: warn)")
    ap.add_argument("--with-stop-gate", action="store_true", help="Also register native Stop verification hook")
    ap.add_argument("--include-subagent-stop", action="store_true", help="Also register SubagentStop (with --with-stop-gate)")
    ap.add_argument("--verify-cmd", default=None, help="Write .claude/stop-gate.json with this verify_command")
    ap.add_argument("--project-dir", default=".")
    ap.add_argument("--dry-run", action="store_true", help="Preview merged JSON without writing (default)")
    ap.add_argument("--apply", action="store_true", help="Backup and losslessly merge hooks into settings")
    ap.add_argument("--uninstall", action="store_true", help="Idempotently remove all Claude Guard Pro hooks")
    args = ap.parse_args(argv)

    proj = pathlib.Path(args.project_dir).resolve()
    dest = proj / ".claude" / "settings.json"
    existing: dict[str, Any] = {}
    if dest.is_file():
        existing = json.loads(dest.read_text(encoding="utf-8"))

    if args.uninstall:
        updated, removed = uninstall_claude_settings(existing)
        if not args.apply and args.dry_run:
            print(json.dumps({"action": "uninstall_dry_run", "target": str(dest), "would_remove": removed}, indent=2))
            return 0
        bak = _backup_existing(dest) if removed > 0 else None
        if dest.is_file() and removed > 0:
            _atomic_write_json(dest, updated)
        print(json.dumps({"action": "uninstall", "target": str(dest), "removed": removed, "backup": bak}, indent=2))
        return 0

    use_stop = bool(args.with_stop_gate or args.include_subagent_stop or args.verify_cmd)
    merged = merge_claude_settings(
        existing,
        SKILL_ROOT,
        mode=args.mode,
        with_stop_gate=use_stop,
        include_subagent_stop=bool(args.include_subagent_stop),
    )

    if not args.apply:
        print(f"# DRY-RUN target: {dest} (mode={args.mode}, stop_gate={use_stop})")
        print(json.dumps(merged, indent=2))
        return 0

    bak = _backup_existing(dest)
    _atomic_write_json(dest, merged)
    cfg_written = None
    if args.verify_cmd:
        cfg_p = proj / ".claude" / "stop-gate.json"
        _atomic_write_json(
            cfg_p,
            {
                "enabled": True,
                "verify_command": args.verify_cmd,
                "timeout_sec": 60,
                "max_strikes": 2,
                "max_total_blocks": 5,
                "skip_when_git_clean": True,
                "block_on_unknown": False,
            },
        )
        cfg_written = str(cfg_p)
    print(
        json.dumps(
            {
                "action": "apply",
                "target": str(dest),
                "mode": args.mode,
                "stop_gate": use_stop,
                "backup": bak,
                "stop_gate_config": cfg_written,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
