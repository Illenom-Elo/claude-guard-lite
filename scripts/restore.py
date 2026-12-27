#!/usr/bin/env python3
"""One-command atomic file restore from Claude Guard & Undo pre-edit backups."""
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

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import ledger  # noqa: E402
import pre_edit_backup as peb  # noqa: E402


def list_snapshots(target_path: pathlib.Path, workspace: pathlib.Path, rules_cfg: dict[str, Any]) -> list[dict[str, Any]]:
    backup_root = peb.backup_root_for(workspace, rules_cfg)
    bucket_dir = backup_root / peb.bucket_key_for(target_path)
    if not bucket_dir.is_dir():
        return []
    baks = sorted(
        [p for p in bucket_dir.iterdir() if p.is_file() and p.name.endswith(".bak")],
        key=lambda p: (peb.parse_backup_timestamp(p.name) or datetime.datetime.min, p.name),
        reverse=True,
    )
    out: list[dict[str, Any]] = []
    for idx, p in enumerate(baks):
        ts = peb.parse_backup_timestamp(p.name)
        out.append(
            {
                "index": idx,
                "timestamp": ts.isoformat() if ts else None,
                "size_bytes": p.stat().st_size,
                "path": str(p),
            }
        )
    return out


def restore_file(
    target_path: pathlib.Path,
    workspace: pathlib.Path,
    rules_cfg: dict[str, Any],
    *,
    index: int = 0,
    apply: bool = False,
) -> dict[str, Any]:
    snaps = list_snapshots(target_path, workspace, rules_cfg)
    if not snaps:
        raise FileNotFoundError(f"No backup snapshots found for {target_path}")
    if index < 0 or index >= len(snaps):
        raise IndexError(f"Snapshot index {index} out of range (0..{len(snaps) - 1})")

    chosen = pathlib.Path(snaps[index]["path"])
    if not apply:
        return {
            "mode": "dry_run",
            "target": str(target_path.resolve()),
            "snapshot": snaps[index],
            "total_snapshots": len(snaps),
            "restored": False,
        }

    safety_bak: str | None = None
    if target_path.is_file():
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        safety_path = chosen.parent / f"{target_path.name}.pre-restore.{stamp}.bak"
        shutil.copy2(target_path, safety_path)
        safety_bak = str(safety_path)

    target_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-restore-", dir=str(target_path.parent))
    try:
        os.close(fd)
        shutil.copy2(chosen, tmp_name)
        os.replace(tmp_name, target_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise

    ledger_rel = str(rules_cfg.get("ledger_file") or ledger.DEFAULT_LEDGER_REL)
    ledger.append_decision(
        workspace,
        {
            "hook": "restore",
            "decision": "restore",
            "target": str(target_path.resolve()),
            "snapshot": str(chosen),
            "safety_backup": safety_bak,
        },
        rel_path=ledger_rel,
    )
    return {
        "mode": "apply",
        "target": str(target_path.resolve()),
        "snapshot": snaps[index],
        "safety_backup": safety_bak,
        "restored": True,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="List or atomically restore pre-edit backup snapshots.")
    ap.add_argument("file", help="Target file path to restore (relative to --workspace or absolute)")
    ap.add_argument("--workspace", default=".", type=pathlib.Path)
    ap.add_argument("--list", action="store_true", dest="do_list", help="List available snapshots")
    ap.add_argument("--index", type=int, default=0, help="Snapshot index (0 = most recent)")
    ap.add_argument("--dry-run", action="store_true", help="Preview restore without modifying disk (default)")
    ap.add_argument("--apply", action="store_true", help="Atomically restore the chosen snapshot")
    args = ap.parse_args(argv)

    workspace = args.workspace.resolve()
    target = pathlib.Path(args.file)
    if not target.is_absolute():
        target = workspace / target
    rules_cfg = peb.load_rules()

    if args.do_list:
        print(json.dumps(list_snapshots(target, workspace, rules_cfg), indent=2))
        return 0

    res = restore_file(target, workspace, rules_cfg, index=args.index, apply=args.apply)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
