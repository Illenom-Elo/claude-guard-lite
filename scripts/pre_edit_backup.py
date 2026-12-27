#!/usr/bin/env python3
"""PreToolUse automatic pre-edit & pre-Bash backup hook (zero dependencies).

Reads binary UTF-8 stdin JSON from Claude Code PreToolUse hooks:
  - Write / Edit / MultiEdit / NotebookEdit: snapshots protected configs or dirty git files
  - Bash: extracts candidate existing workspace file targets of destructive/modifying ops
    (rm, mv, cp, del, Remove-Item, Set-Content, Out-File, Clear-Content, Add-Content, Move-Item, Copy-Item,
    sed -i, tee, >, >>, truncate) and snapshots them before run
  - Logs backup receipts to .agent-guard/decisions.jsonl and writes bucket manifest.json
    for one-command rollback via scripts/restore.py.
  - Always exits 0 (non-blocking).
"""
from __future__ import annotations

import datetime
import hashlib
import json
import locale
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
from typing import Any

SKILL_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_RULES_PATH = SKILL_ROOT / "references" / "guard_rules.json"
BAK_TS_RE = re.compile(r"\.(\d{8}_\d{6})(?:-\d+)?\.bak$")
BASH_MUTATING_CMD_RE = re.compile(
    r"(?i)(?:\b(?:rm|del|Remove-Item|Set-Content|Out-File|Clear-Content|Add-Content|Move-Item|Copy-Item|"
    r"mv|cp|tee|truncate|sed)\b|>{1,2}\s*\S)"
)
REDIRECT_TARGET_RE = re.compile(r">{1,2}\s*[\"']?([^\s\"';&|]+)[\"']?")

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import ledger  # noqa: E402


def load_rules(rules_path: pathlib.Path = DEFAULT_RULES_PATH) -> dict[str, Any]:
    return json.loads(rules_path.read_text(encoding="utf-8"))


def bucket_key_for(target_path: pathlib.Path) -> str:
    return hashlib.sha1(str(target_path.resolve()).encode("utf-8")).hexdigest()[:8]


def backup_root_for(workspace: pathlib.Path, rules_cfg: dict[str, Any]) -> pathlib.Path:
    ret = rules_cfg.get("backup_retention", {})
    override = os.environ.get("AGENT_GUARD_BACKUP_DIR")
    return pathlib.Path(override) if override else (workspace / ret.get("backup_dir", ".agent-guard-backups"))


def is_protected_file(file_path: pathlib.Path, workspace: pathlib.Path, protected_paths: list[str]) -> bool:
    try:
        rel = file_path.resolve().relative_to(workspace.resolve()).as_posix()
    except ValueError:
        rel = file_path.as_posix()
    for pp in protected_paths:
        clean = pp.replace("\\", "/").strip("/")
        if rel == clean or rel.startswith(clean + "/") or f"/{clean}" in f"/{rel}":
            return True
    return False


def is_git_dirty(file_path: pathlib.Path, workspace: pathlib.Path) -> bool:
    """Return True if file_path has uncommitted modifications in git."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(workspace), "status", "--porcelain", "--", str(file_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=3,
            check=False,
        )
        return proc.returncode == 0 and bool(proc.stdout.decode("utf-8", errors="replace").strip())
    except Exception:
        return False


def parse_backup_timestamp(name: str) -> datetime.datetime | None:
    m = BAK_TS_RE.search(name)
    if not m:
        return None
    try:
        return datetime.datetime.strptime(m.group(1), "%Y%m%d_%H%M%S")
    except ValueError:
        return None


def prune_backups(
    backup_root: pathlib.Path,
    bucket_dir: pathlib.Path,
    keep_per_file: int,
    keep_total_days: int,
    keep_total_max: int,
    now: datetime.datetime | None = None,
) -> dict[str, Any]:
    now_dt = now or datetime.datetime.now()
    cutoff = now_dt - datetime.timedelta(days=keep_total_days)
    removed = 0

    bucket_files = sorted(
        [p for p in bucket_dir.iterdir() if p.is_file() and p.name.endswith(".bak")],
        key=lambda p: parse_backup_timestamp(p.name) or datetime.datetime.min,
        reverse=True,
    )
    for old in bucket_files[keep_per_file:]:
        try:
            old.unlink()
            removed += 1
        except OSError:
            pass

    all_baks = []
    for sub in backup_root.iterdir():
        if not sub.is_dir():
            continue
        for f in sub.iterdir():
            if f.is_file() and f.name.endswith(".bak"):
                ts = parse_backup_timestamp(f.name) or datetime.datetime.min
                all_baks.append((ts, f))

    all_baks.sort(key=lambda pair: pair[0])
    excess = max(0, len(all_baks) - keep_total_max)
    protected_recent = 0
    for ts, f in all_baks:
        if excess <= 0:
            break
        if ts >= cutoff:
            protected_recent += 1
            continue
        try:
            f.unlink()
            removed += 1
            excess -= 1
        except OSError:
            pass

    alert_path = backup_root / "backup-cap-alert.txt"
    remaining = len(all_baks) - removed
    if remaining > keep_total_max:
        alert_path.write_text(
            f"status=SOFT_CAP_EXCEEDED remaining={remaining} soft_cap={keep_total_max} "
            f"hard_floor_days={keep_total_days} kept_recent={protected_recent}\n",
            encoding="utf-8",
        )
    elif alert_path.exists():
        try:
            alert_path.unlink()
        except OSError:
            pass

    return {"removed": removed, "remaining": remaining, "cap_alert": remaining > keep_total_max}


def extract_bash_target_files(command: str, workspace: pathlib.Path) -> list[pathlib.Path]:
    """Extract existing workspace files targeted by mutating/destructive Bash commands."""
    if not BASH_MUTATING_CMD_RE.search(command):
        return []
    candidates: list[str] = []
    for m in REDIRECT_TARGET_RE.finditer(command):
        candidates.append(m.group(1))
    for seg in re.split(r"[;&|]+", command):
        seg = seg.strip()
        if not seg:
            continue
        try:
            tokens = shlex.split(seg, posix=(os.name != "nt"))
        except ValueError:
            tokens = seg.split()
        if not tokens:
            continue
        cmd0 = tokens[0].lower()
        if cmd0 in (
            "rm", "del", "remove-item", "set-content", "out-file", "clear-content", "add-content",
            "move-item", "copy-item", "mv", "cp", "tee", "truncate", "sed",
        ):
            for tok in tokens[1:]:
                if not tok.startswith("-") and tok not in (">", ">>") and not tok.startswith("-path:"):
                    candidates.append(tok)
                elif tok.lower().startswith("-path:"):
                    candidates.append(tok.split(":", 1)[1].strip('"').strip("'"))

    ws_res = workspace.resolve()
    expanded: list[str] = []
    for raw in candidates:
        if any(ch in raw for ch in "*?["):
            pattern = raw
            if pathlib.Path(pattern).is_absolute():
                try:
                    pattern = str(pathlib.Path(pattern).relative_to(workspace))
                except ValueError:
                    continue
            try:
                for hit in sorted(workspace.glob(pattern)):
                    expanded.append(str(hit))
            except (NotImplementedError, OSError, ValueError):
                continue
        else:
            expanded.append(raw)
    out: list[pathlib.Path] = []
    seen: set[pathlib.Path] = set()
    for raw in expanded:
        p = pathlib.Path(raw)
        if not p.is_absolute():
            p = workspace / p
        try:
            rp = p.resolve()
            rp.relative_to(ws_res)
        except (OSError, ValueError):
            continue
        if rp.is_file() and rp not in seen:
            seen.add(rp)
            out.append(rp)
    return out


def backup_file_if_needed(
    target_path: pathlib.Path,
    workspace: pathlib.Path,
    rules_cfg: dict[str, Any],
    *,
    force: bool = False,
    now: datetime.datetime | None = None,
) -> dict[str, Any]:
    if not target_path.exists() or not target_path.is_file():
        return {"backed_up": False, "reason": "file_missing"}

    ret = rules_cfg.get("backup_retention", {})
    protected = is_protected_file(target_path, workspace, rules_cfg.get("protected_paths", []))
    dirty = bool(ret.get("backup_dirty_git_files", True)) and is_git_dirty(target_path, workspace)

    if not force and not protected and not dirty:
        return {"backed_up": False, "reason": "not_protected_or_dirty"}

    now_dt = now or datetime.datetime.now()
    backup_root = backup_root_for(workspace, rules_cfg)
    bucket_dir = backup_root / bucket_key_for(target_path)
    bucket_dir.mkdir(parents=True, exist_ok=True)

    stamp = now_dt.strftime("%Y%m%d_%H%M%S")
    dest = bucket_dir / f"{target_path.name}.{stamp}.bak"
    suffix = 2
    while dest.exists():
        dest = bucket_dir / f"{target_path.name}.{stamp}-{suffix}.bak"
        suffix += 1

    shutil.copy2(target_path, dest)
    try:
        manifest_p = bucket_dir / "manifest.json"
        manifest_p.write_text(
            json.dumps(
                {
                    "original_path": str(target_path.resolve()),
                    "filename": target_path.name,
                    "updated_at": now_dt.isoformat(),
                },
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
    except OSError:
        pass

    prune_info = prune_backups(
        backup_root=backup_root,
        bucket_dir=bucket_dir,
        keep_per_file=int(ret.get("keep_per_file", 5)),
        keep_total_days=int(ret.get("keep_total_days", 7)),
        keep_total_max=int(ret.get("keep_total_max", 600)),
        now=now_dt,
    )
    trigger = "bash_mutating" if force and not protected and not dirty else ("protected" if protected else "dirty_git")
    return {
        "backed_up": True,
        "trigger": trigger,
        "target": str(target_path.resolve()),
        "backup_path": str(dest),
        "prune": prune_info,
    }


def read_stdin_utf8() -> str:
    """Decode hook stdin with zero-dependency fallback: utf-8-sig -> preferred encoding -> gb18030 -> replace."""
    raw = sys.stdin.buffer.read()
    if not raw:
        return ""
    try:
        pref = locale.getpreferredencoding(False) or ""
    except Exception:
        pref = ""
    candidates = ["utf-8-sig"]
    for enc in (pref, "gb18030"):
        if enc and enc.lower() not in {c.lower() for c in candidates}:
            candidates.append(enc)
    for enc in candidates:
        try:
            return raw.decode(enc).strip()
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8-sig", errors="replace").strip()


def main() -> int:
    workspace = pathlib.Path.cwd()
    ledger_rel = ledger.DEFAULT_LEDGER_REL
    try:
        raw = read_stdin_utf8()
        if not raw:
            return 0
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            return 0

        rules_cfg = load_rules()
        ledger_rel = str(rules_cfg.get("ledger_file") or ledger.DEFAULT_LEDGER_REL)
        if payload.get("cwd"):
            workspace = pathlib.Path(str(payload["cwd"]))

        session_id = str(payload.get("session_id") or "")
        tool_name = str(payload.get("tool_name") or payload.get("tool") or "")
        tool_input = payload.get("tool_input") or payload.get("input") or {}
        if not isinstance(tool_input, dict):
            return 0

        write_tools = set(rules_cfg.get("write_tools", []))
        cmd_tools = set(rules_cfg.get("command_tools", []))

        results: list[dict[str, Any]] = []
        if tool_name in cmd_tools:
            command = str(tool_input.get("command") or tool_input.get("cmd") or "").strip()
            for target in extract_bash_target_files(command, workspace):
                res = backup_file_if_needed(target, workspace, rules_cfg, force=True)
                if res.get("backed_up"):
                    results.append(res)
        elif not tool_name or tool_name in write_tools:
            raw_path = (
                tool_input.get("file_path")
                or tool_input.get("filePath")
                or tool_input.get("path")
                or tool_input.get("target_file")
            )
            if raw_path:
                target = pathlib.Path(str(raw_path))
                if not target.is_absolute():
                    target = workspace / target
                res = backup_file_if_needed(target, workspace, rules_cfg)
                if res.get("backed_up"):
                    results.append(res)

        for r in results:
            ledger.append_decision(
                workspace,
                {
                    "hook": "pre_edit_backup",
                    "session_id": session_id,
                    "tool_name": tool_name or "Write",
                    "decision": "backup",
                    "trigger": r["trigger"],
                    "target": r["target"],
                    "backup_path": r["backup_path"],
                },
                rel_path=ledger_rel,
            )
        return 0
    except Exception as exc:
        ledger.append_decision(
            workspace,
            {
                "hook": "pre_edit_backup",
                "decision": "error",
                "reason": f"{type(exc).__name__}: {exc}",
            },
            rel_path=ledger_rel,
        )
        sys.stderr.buffer.write(
            f"[pre-edit-backup] fail-open internal error: {type(exc).__name__}: {exc}\n".encode("utf-8")
        )
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
