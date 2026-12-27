#!/usr/bin/env python3
"""Tri-state (PASS / FAIL / UNKNOWN) verification runner and workspace fingerprinter."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
from typing import Any

ABS_DATE_RE = re.compile(r"\b20\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])\b")


def workspace_fingerprint(cwd: pathlib.Path) -> dict[str, Any]:
    """Compute a deterministic fingerprint of real workspace state via git status + git diff.
    Falls back to a bounded directory mtime hash if cwd is not a git repository.
    """
    try:
        st = subprocess.run(
            ["git", "-C", str(cwd), "status", "--porcelain"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=5,
            check=False,
        )
        if st.returncode == 0:
            diff = subprocess.run(
                ["git", "-C", str(cwd), "diff"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=8,
                check=False,
            )
            h = hashlib.sha256()
            h.update(st.stdout)
            h.update(b"\x00")
            h.update(diff.stdout)
            dirty = [l[3:].strip() for l in st.stdout.decode("utf-8", errors="replace").splitlines() if len(l) >= 4]
            return {"source": "git", "hash": h.hexdigest()[:16], "dirty_count": len(dirty)}
    except Exception:
        pass

    h = hashlib.sha256()
    count = 0
    for root, dirs, files in os.walk(cwd):
        dirs[:] = sorted(d for d in dirs if d not in (".git", "node_modules", "__pycache__", ".claude"))
        for fn in sorted(files):
            fp = pathlib.Path(root) / fn
            try:
                st_info = fp.stat()
                h.update(f"{fp.relative_to(cwd).as_posix()}:{st_info.st_size}:{int(st_info.st_mtime)}\n".encode("utf-8"))
                count += 1
                if count >= 500:
                    break
            except OSError:
                continue
        if count >= 500:
            break
    return {"source": "fs_mtime", "hash": h.hexdigest()[:16], "dirty_count": None}


def _concise_tail(stdout: bytes, stderr: bytes, limit: int = 160) -> str:
    combined = (stderr.decode("utf-8", errors="replace") + "\n" + stdout.decode("utf-8", errors="replace")).splitlines()
    non_empty = [l.strip() for l in combined if l.strip()]
    tail = non_empty[-1] if non_empty else "no output"
    return tail[: limit - 3] + "..." if len(tail) > limit else tail


def run_verify_command(command: str | list[str] | None, cwd: pathlib.Path, timeout_sec: float = 60.0) -> dict[str, Any]:
    """Run configured verification command and classify into strict PASS / FAIL / UNKNOWN.

    Windows notes: launchers such as npm/pnpm/yarn are .cmd batch shims that cannot be spawned
    directly; they are resolved via shutil.which() and executed through the command interpreter.
    Strings containing shell operators (&&, ||, |, ;, >, <) are executed through the shell.
    """
    if not command:
        return {"state": "UNKNOWN", "rc": None, "summary": "no verify_command configured"}
    try:
        shell_mode = False
        if isinstance(command, str):
            shell_mode = bool(re.search(r"&&|\|\||[|;<>]", command))
            if shell_mode:
                args: Any = command
            else:
                raw_args = shlex.split(command, posix=(os.name != "nt"))
                args = [
                    t[1:-1] if (os.name == "nt" and len(t) >= 2 and t[0] == t[-1] and t[0] in ('"', "'")) else t
                    for t in raw_args
                ]
        else:
            args = list(command)
        if not shell_mode:
            if not args:
                return {"state": "UNKNOWN", "rc": None, "summary": "empty verify_command"}
            exe = shutil.which(args[0]) or (args[0] if os.path.isfile(args[0]) else None)
            if not exe:
                return {"state": "UNKNOWN", "rc": None, "summary": f"executable not found: {args[0]}"}
            if os.name == "nt" and exe.lower().endswith((".cmd", ".bat")):
                args = [os.environ.get("COMSPEC", "cmd.exe"), "/c", exe, *args[1:]]
            else:
                args = [exe, *args[1:]]
        proc = subprocess.run(
            args,
            cwd=str(cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout_sec,
            check=False,
            shell=shell_mode,
        )
    except subprocess.TimeoutExpired:
        return {"state": "UNKNOWN", "rc": None, "summary": f"timed out after {timeout_sec}s"}
    except FileNotFoundError as exc:
        return {"state": "UNKNOWN", "rc": None, "summary": f"executable not found: {exc.filename or command}"}
    except Exception as exc:
        return {"state": "UNKNOWN", "rc": None, "summary": f"runner error: {type(exc).__name__}: {exc}"}

    tail = _concise_tail(proc.stdout, proc.stderr)
    if proc.returncode == 0:
        return {"state": "PASS", "rc": 0, "summary": tail}
    return {"state": "FAIL", "rc": proc.returncode, "summary": tail}


def check_fixture_dates(paths: list[pathlib.Path]) -> dict[str, Any]:
    hits = []
    for p in paths:
        if not p.exists():
            return {"state": "UNKNOWN", "reason": f"fixture_path_missing: {p}"}
        files = [p] if p.is_file() else [f for f in p.rglob("*") if f.is_file() and f.suffix in (".py", ".js", ".ts", ".mjs", ".json")]
        for f in files:
            txt = f.read_text(encoding="utf-8", errors="replace")
            matches = ABS_DATE_RE.findall(txt)
            if matches:
                hits.append({"file": str(f), "dates": sorted(set(matches))[:5]})
    if hits:
        return {"state": "FAIL", "hardcoded_dates": hits}
    return {"state": "PASS", "hardcoded_dates": []}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Tri-state verification CLI (PASS / FAIL / UNKNOWN).")
    ap.add_argument("--cwd", default=".", type=pathlib.Path)
    ap.add_argument("--verify-cmd", default=None)
    ap.add_argument("--timeout", type=float, default=60.0)
    ap.add_argument("--fixture-dir", action="append", default=[])
    args = ap.parse_args(argv)

    cwd = args.cwd.resolve()
    fp = workspace_fingerprint(cwd)
    ver = run_verify_command(args.verify_cmd, cwd, timeout_sec=args.timeout)
    fix = check_fixture_dates([pathlib.Path(d) for d in args.fixture_dir]) if args.fixture_dir else {"state": "PASS", "skipped": True}

    states = {ver["state"], fix["state"]}
    overall = "FAIL" if "FAIL" in states else ("UNKNOWN" if "UNKNOWN" in states else "PASS")
    rc = 1 if overall == "FAIL" else (2 if overall == "UNKNOWN" else 0)
    print(json.dumps({"overall": overall, "workspace": fp, "verify": ver, "fixture_dates": fix}, indent=2))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
