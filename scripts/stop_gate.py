#!/usr/bin/env python3
"""Native Claude Code Stop & SubagentStop verification gate (zero dependencies).

Reads Claude Code's native binary UTF-8 stdin payload:
  session_id, cwd, transcript_path, hook_event_name, stop_hook_active, last_assistant_message

Outputs native Claude Code Stop hook JSON (always exit 0):
  - {}                                   -> allow stop
  - {"decision": "block", "reason": ...} -> block stop with concise 1-2 line failure reason
"""
from __future__ import annotations

import datetime
import hashlib
import json
import locale
import os
import pathlib
import re
import sys
import tempfile
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import verify_handoff as vh  # noqa: E402

SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9._-]+")
CONFIG_REL = pathlib.Path(".claude") / "stop-gate.json"
STATE_DIR_REL = pathlib.Path(".claude") / "stop-gate-state"


def _safe_session_id(sid: str) -> str:
    cleaned = SAFE_ID_RE.sub("_", str(sid or "default").strip()).strip("._")
    return (cleaned or "default")[:96]


def _atomic_write_json(path: pathlib.Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-sg-", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_config(cwd: pathlib.Path) -> dict[str, Any] | None:
    cfg_path = cwd / CONFIG_REL
    if not cfg_path.is_file():
        return None
    try:
        obj = json.loads(cfg_path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def extract_last_assistant_message(payload: dict[str, Any]) -> str:
    direct = payload.get("last_assistant_message")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    tpath = payload.get("transcript_path")
    if not tpath:
        return ""
    p = pathlib.Path(str(tpath))
    if not p.is_file():
        return ""
    last_msg = ""
    try:
        for raw in p.read_text(encoding="utf-8", errors="replace").splitlines():
            s = raw.strip()
            if not s:
                continue
            try:
                row = json.loads(s)
            except json.JSONDecodeError:
                continue
            if not isinstance(row, dict):
                continue
            role = row.get("role") or (row.get("message") or {}).get("role")
            if role == "assistant":
                content = row.get("content") or (row.get("message") or {}).get("content")
                if isinstance(content, str):
                    last_msg = content.strip()
                elif isinstance(content, list):
                    texts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
                    if texts:
                        last_msg = " ".join(texts).strip()
    except OSError:
        return ""
    return last_msg


def combined_progress_hash(ws_hash: str, last_msg: str) -> str:
    norm_msg = re.sub(r"\s+", " ", (last_msg or "").strip())[:1000]
    raw = f"{ws_hash}|{norm_msg}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def evaluate_stop_hook(payload: dict[str, Any]) -> dict[str, Any]:
    cwd = pathlib.Path(str(payload.get("cwd") or os.getcwd())).resolve()
    cfg = load_config(cwd)
    if not cfg or not cfg.get("enabled", True):
        return {}

    session_id = _safe_session_id(str(payload.get("session_id") or "default"))
    stop_hook_active = bool(payload.get("stop_hook_active", False))
    if bool(cfg.get("skip_when_git_clean", True)) and _git_worktree_clean(cwd):
        return {}
    last_msg = extract_last_assistant_message(payload)
    ws_fp = vh.workspace_fingerprint(cwd)
    prog_hash = combined_progress_hash(ws_fp["hash"], last_msg)

    state_file = cwd / STATE_DIR_REL / f"{session_id}.json"
    prev_state: dict[str, Any] = {}
    if state_file.is_file():
        try:
            prev_state = json.loads(state_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            prev_state = {}

    ver = vh.run_verify_command(
        cfg.get("verify_command"),
        cwd,
        timeout_sec=float(cfg.get("timeout_sec", 60.0)),
    )
    now_iso = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()

    # Check PASS
    if ver["state"] == "PASS":
        _atomic_write_json(
            state_file,
            {
                "session_id": session_id,
                "status": "passed",
                "strike_count": 0,
                "last_progress_hash": prog_hash,
                "last_verify": ver,
                "updated_at": now_iso,
            },
        )
        return {}

    # Check UNKNOWN (never coerced to PASS; allow stop unless block_on_unknown=True)
    if ver["state"] == "UNKNOWN" and not bool(cfg.get("block_on_unknown", False)):
        _atomic_write_json(
            state_file,
            {
                "session_id": session_id,
                "status": "unknown_allowed",
                "strike_count": 0,
                "last_progress_hash": prog_hash,
                "last_verify": ver,
                "updated_at": now_iso,
            },
        )
        return {}

    # FAIL (or UNKNOWN with block_on_unknown=True): apply stop_hook_active anti-loop breaker
    prev_hash = str(prev_state.get("last_progress_hash") or "")
    strikes = int(prev_state.get("strike_count", 0))
    if stop_hook_active and prev_hash and prog_hash == prev_hash:
        strikes += 1
    elif prev_hash and prog_hash != prev_hash:
        strikes = 0

    max_strikes = max(1, int(cfg.get("max_strikes", 2)))
    total_blocks = int(prev_state.get("total_blocks", 0)) + 1
    max_total_blocks = max(1, int(cfg.get("max_total_blocks", 5)))
    if total_blocks > max_total_blocks:
        _atomic_write_json(
            state_file,
            {
                "session_id": session_id,
                "status": "paused_total_cap",
                "strike_count": strikes,
                "total_blocks": total_blocks - 1,
                "last_progress_hash": prog_hash,
                "last_verify": ver,
                "updated_at": now_iso,
            },
        )
        return {}
    if stop_hook_active and strikes >= max_strikes:
        _atomic_write_json(
            state_file,
            {
                "session_id": session_id,
                "status": "paused_need_human",
                "strike_count": strikes,
                "total_blocks": total_blocks - 1,
                "last_progress_hash": prog_hash,
                "last_verify": ver,
                "updated_at": now_iso,
            },
        )
        # Allow stop cleanly to break infinite Stop loop and hand back to human
        return {}

    _atomic_write_json(
        state_file,
        {
            "session_id": session_id,
            "status": "blocked",
            "strike_count": strikes,
            "total_blocks": total_blocks,
            "last_progress_hash": prog_hash,
            "last_verify": ver,
            "updated_at": now_iso,
        },
    )
    reason = f"{ver['state']} (rc={ver['rc']}): {ver['summary']}. Fix and re-run verification."
    if total_blocks >= max_total_blocks:
        reason = f"{reason} (final gate block {total_blocks}/{max_total_blocks}; next stop will be handed back to you)"
    if strikes >= 1:
        reason = f"No workspace/message progress detected (strike {strikes}/{max_strikes}). {reason}"
    return {"decision": "block", "reason": reason}


def read_stdin_utf8() -> str:
    """Decode hook stdin with zero-dependency fallback chain: utf-8-sig -> preferred encoding -> gb18030 -> replace."""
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


def _git_worktree_clean(cwd: pathlib.Path) -> bool:
    """True only when cwd is a git repo and `git status --porcelain` is empty."""
    import subprocess

    try:
        st = subprocess.run(
            ["git", "-C", str(cwd), "status", "--porcelain"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=5,
            check=False,
        )
        if st.returncode != 0:
            return False
        lines = [l for l in st.stdout.decode("utf-8", errors="replace").splitlines() if l.strip()]
        ignored_prefixes = (".claude/", ".agent-guard/", ".agent-guard-backups/")
        relevant = []
        for l in lines:
            path_part = l[3:].strip().strip('"') if len(l) >= 4 else ""
            if path_part.startswith(ignored_prefixes):
                continue
            relevant.append(path_part)
        return not relevant
    except Exception:
        return False


def main() -> int:
    try:
        raw = read_stdin_utf8()
        if not raw:
            sys.stdout.buffer.write(b"{}\n")
            return 0
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            sys.stdout.buffer.write(b"{}\n")
            return 0
        out = evaluate_stop_hook(payload)
        sys.stdout.buffer.write((json.dumps(out, ensure_ascii=False) + "\n").encode("utf-8"))
        return 0
    except Exception as exc:
        sys.stderr.buffer.write(f"[stop-gate] fail-open error: {type(exc).__name__}: {exc}\n".encode("utf-8"))
        sys.stdout.buffer.write(b"{}\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
