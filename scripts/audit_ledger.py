#!/usr/bin/env python3
"""Audit real decisions.jsonl, backup buckets, and hook encoding produced by Claude Guard & Undo."""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import Any

SKILL_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import ledger  # noqa: E402
import pre_edit_backup as peb  # noqa: E402

UTF8_BOM = b"\xef\xbb\xbf"


def lint_hook_scripts(scripts_dir: pathlib.Path) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for name in ("command_guard.py", "pre_edit_backup.py"):
        fp = scripts_dir / name
        if not fp.is_file():
            issues.append({"file": name, "issue": "missing_script"})
            continue
        raw = fp.read_bytes()
        if raw.startswith(UTF8_BOM):
            issues.append({"file": name, "issue": "utf8_bom_present"})
        if b"\r\n" in raw:
            issues.append({"file": name, "issue": "crlf_line_endings", "severity": "info"})
        text = raw.decode("utf-8", errors="replace")
        if "sys.stdin.buffer.read(" not in text:
            issues.append({"file": name, "issue": "missing_binary_utf8_stdin"})
    return issues


def audit_workspace(workspace: pathlib.Path, rules_cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = rules_cfg or peb.load_rules()
    ledger_rel = str(cfg.get("ledger_file") or ledger.DEFAULT_LEDGER_REL)
    lp = ledger.ledger_path_for(workspace, ledger_rel)
    rows, bad_lines = ledger.read_ledger(lp)

    tally = {"allow": 0, "warn": 0, "deny": 0, "backup": 0, "restore": 0, "error": 0, "other": 0}
    recent_alerts: list[dict[str, Any]] = []
    for r in rows:
        dec = str(r.get("decision", "other")).lower()
        if dec in tally:
            tally[dec] += 1
        else:
            tally["other"] += 1
        if dec in ("warn", "deny", "error"):
            recent_alerts.append(
                {
                    "ts": r.get("ts"),
                    "hook": r.get("hook"),
                    "decision": dec,
                    "rule_id": r.get("rule_id"),
                    "preview": r.get("command_preview") or r.get("reason") or "",
                }
            )

    backup_root = peb.backup_root_for(workspace, cfg)
    buckets = 0
    snapshots = 0
    if backup_root.is_dir():
        for sub in backup_root.iterdir():
            if sub.is_dir():
                baks = [f for f in sub.iterdir() if f.is_file() and f.name.endswith(".bak")]
                if baks:
                    buckets += 1
                    snapshots += len(baks)
    cap_alert = (backup_root / "backup-cap-alert.txt").is_file()
    hook_issues = lint_hook_scripts(SKILL_ROOT / "scripts")

    attention = []
    if bad_lines >= 3:
        attention.append(f"malformed_ledger_lines={bad_lines}")
    if tally["error"] > 0:
        attention.append(f"hook_errors={tally['error']}")
    if cap_alert:
        attention.append("backup_soft_cap_exceeded")
    blocking_hook_issues = [i for i in hook_issues if i.get("severity") != "info"]
    if blocking_hook_issues:
        attention.append(f"hook_encoding_issues={len(blocking_hook_issues)}")

    return {
        "status": "ATTENTION" if attention else "OK",
        "attention": attention,
        "ledger_path": str(lp),
        "total_events": len(rows),
        "malformed_lines": bad_lines,
        "tally": tally,
        "recent_alerts": recent_alerts[-10:],
        "backups": {
            "root": str(backup_root),
            "buckets": buckets,
            "snapshots": snapshots,
            "cap_alert": cap_alert,
        },
        "hook_lint_issues": hook_issues,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Audit real Claude Guard & Undo ledger and backups.")
    ap.add_argument("--workspace", default=".", type=pathlib.Path)
    args = ap.parse_args(argv)
    res = audit_workspace(args.workspace.resolve())
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 2 if res["status"] == "ATTENTION" else 0


if __name__ == "__main__":
    raise SystemExit(main())
