#!/usr/bin/env python3
"""Fail-open JSONL decision ledger shared by Claude Guard & Undo hooks."""
from __future__ import annotations

import datetime
import json
import os
import pathlib
from typing import Any

DEFAULT_LEDGER_REL = ".agent-guard/decisions.jsonl"


def ledger_path_for(workspace: pathlib.Path, rel_path: str = DEFAULT_LEDGER_REL) -> pathlib.Path:
    override = os.environ.get("CLAUDE_GUARD_LEDGER")
    if override:
        return pathlib.Path(override)
    return workspace / rel_path


def append_decision(
    workspace: pathlib.Path,
    record: dict[str, Any],
    rel_path: str = DEFAULT_LEDGER_REL,
) -> bool:
    """Append a single UTF-8 JSONL event fail-open. Never raises."""
    try:
        lp = ledger_path_for(workspace, rel_path)
        lp.parent.mkdir(parents=True, exist_ok=True)
        payload = dict(record)
        payload.setdefault(
            "ts",
            datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat(),
        )
        line = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
        with open(lp, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(line)
        return True
    except OSError:
        return False


def read_ledger(ledger_path: pathlib.Path) -> tuple[list[dict[str, Any]], int]:
    """Read valid JSONL records and count malformed lines."""
    rows: list[dict[str, Any]] = []
    bad = 0
    if not ledger_path.is_file():
        return rows, bad
    with open(ledger_path, "r", encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            s = raw.strip()
            if not s or s.startswith("#"):
                continue
            try:
                obj = json.loads(s)
            except json.JSONDecodeError:
                bad += 1
                continue
            if isinstance(obj, dict):
                rows.append(obj)
            else:
                bad += 1
    return rows, bad
