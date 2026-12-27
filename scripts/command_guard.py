#!/usr/bin/env python3
"""Deterministic Claude Code PreToolUse command safety guard (zero dependencies).

Reads a PreToolUse JSON payload from binary UTF-8 stdin, evaluates command-execution
tools against references/guard_rules.json, logs every decision to
.agent-guard/decisions.jsonl, and enforces warn (default) or block mode:
  - warn mode:  exit 0 + standard Claude Code additionalContext warning JSON
  - block mode: exit 2 + standard Claude Code permissionDecision=deny JSON + stderr
  - fail-open:  exit 0 on malformed stdin or internal error (logs decision=error)
"""
from __future__ import annotations

import argparse
import json
import locale
import os
import pathlib
import re
import shlex
import sys
from typing import Any

SKILL_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_RULES_PATH = SKILL_ROOT / "references" / "guard_rules.json"

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import ledger  # noqa: E402


def load_rules(rules_path: pathlib.Path = DEFAULT_RULES_PATH) -> dict[str, Any]:
    return json.loads(rules_path.read_text(encoding="utf-8"))


def strip_quoted_echo_segments(command: str) -> str:
    """Mask single/double quoted string literals in benign echo/printf calls to avoid false positives."""
    if not re.match(r"^\s*(echo|printf|Write-Output|Write-Host)\b", command, flags=re.I):
        return command
    return re.sub(r'(["\'])(?:\\.|(?!\1).)*\1', '""', command)


def has_git_wildcard_add(command: str) -> bool:
    """Quote-aware detector for `git add .`, `git add -A`, `git add --all` without flagging `.env.example`."""
    segments = re.split(r"[;&|]+", command)
    for seg in segments:
        seg = seg.strip()
        if not seg:
            continue
        try:
            tokens = shlex.split(seg, posix=True)
        except ValueError:
            tokens = seg.split()
        if len(tokens) < 3 or tokens[0].lower() != "git" or tokens[1].lower() != "add":
            continue
        for tok in tokens[2:]:
            if tok in (".", "./", "-A", "--all"):
                return True
    return False


def _norm_cmd_text(command: str) -> str:
    return command.replace("\\", "/")


def deletes_protected_path(command: str, protected_paths: list[str]) -> str | None:
    """Detect mutating commands (delete / overwrite / move / redirect) targeting any protected path."""
    mut_re = re.compile(
        r"(?i)(\b(rm|del|rd|rmdir|unlink|Remove-Item|Set-Content|Out-File|Clear-Content|Add-Content|"
        r"Move-Item|Copy-Item|mv|cp|tee|truncate|sed\s+-i)\b|>{1,2})"
    )
    if not mut_re.search(command):
        return None
    norm_cmd = _norm_cmd_text(command)
    for pp in protected_paths:
        clean = pp.replace("\\", "/").strip("/")
        if not clean:
            continue
        if re.search(rf"(^|[\s\"'/]){re.escape(clean)}([\s\"'/;]|$)", norm_cmd):
            return clean
    skill_norm = _norm_cmd_text(str(SKILL_ROOT)).lower()
    if skill_norm and skill_norm in norm_cmd.lower():
        return "guard-skill-scripts"
    return None


def _norm_path(path_text: str, workspace: pathlib.Path) -> str:
    raw = path_text.strip().strip('"').strip("'")
    if not raw:
        return ""
    candidate = pathlib.Path(raw)
    if not candidate.is_absolute():
        candidate = workspace / candidate
    try:
        resolved = os.path.realpath(str(candidate))
    except OSError:
        resolved = str(candidate)
    return resolved.replace("\\", "/").lower()


def targets_protected_path(file_path: str, workspace: pathlib.Path, protected_paths: list[str]) -> str | None:
    """Resolve 8.3 short names / symlinks via realpath and check protected path + own skill dir."""
    norm = _norm_path(file_path, workspace)
    if not norm:
        return None
    skill_norm = _norm_path(str(SKILL_ROOT), workspace)
    if skill_norm and (norm == skill_norm or norm.startswith(skill_norm.rstrip("/") + "/")):
        return "guard-skill-scripts"
    for pp in protected_paths:
        clean = pp.replace("\\", "/").strip("/").lower()
        if not clean:
            continue
        if norm == clean or norm.endswith("/" + clean) or ("/" + clean + "/") in norm:
            return pp
    return None


def evaluate_command(command: str, rules_cfg: dict[str, Any]) -> dict[str, Any]:
    """Return {'allowed': bool, 'rule_id': ..., 'reason': ..., 'remediation': ...}."""
    sanitized = strip_quoted_echo_segments(command)

    if has_git_wildcard_add(sanitized):
        return {
            "allowed": False,
            "rule_id": "git-wildcard-add",
            "reason": "Wildcard staging (git add . / -A / --all) risks committing unrelated or secret files.",
            "remediation": "Stage explicit file paths instead: git add path/to/file.py",
        }

    hit_pp = deletes_protected_path(sanitized, rules_cfg.get("protected_paths", []))
    if hit_pp:
        return {
            "allowed": False,
            "rule_id": "protected-path-delete",
            "reason": f"Attempted deletion of protected path '{hit_pp}'.",
            "remediation": "Protected paths cannot be deleted autonomously. Confirm with the user first.",
        }

    for rule in rules_cfg.get("rules", []):
        if re.search(rule["pattern"], sanitized):
            return {
                "allowed": False,
                "rule_id": rule["id"],
                "reason": rule["reason"],
                "remediation": rule["remediation"],
            }

    return {"allowed": True, "rule_id": None, "reason": "", "remediation": ""}


def resolve_mode(cli_mode: str | None, rules_cfg: dict[str, Any]) -> str:
    env_mode = (os.environ.get("CLAUDE_GUARD_MODE") or "").strip().lower()
    raw = (cli_mode or env_mode or str(rules_cfg.get("mode", "warn"))).strip().lower()
    return raw if raw in ("warn", "block") else "warn"


def read_stdin_utf8() -> str:
    """Decode hook stdin with zero-dependency fallback chain: utf-8-sig -> preferred encoding -> gb18030 -> replace."""
    raw = sys.stdin.buffer.read()
    if not raw:
        return ""
    pref = ""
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--mode", choices=["warn", "block"], default=None)
    parser.add_argument("--rules", type=pathlib.Path, default=DEFAULT_RULES_PATH)
    args, _ = parser.parse_known_args(argv)

    workspace = pathlib.Path.cwd()
    ledger_rel = ledger.DEFAULT_LEDGER_REL
    try:
        raw = read_stdin_utf8()
        if not raw:
            return 0
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            return 0

        rules_cfg = load_rules(args.rules)
        ledger_rel = str(rules_cfg.get("ledger_file") or ledger.DEFAULT_LEDGER_REL)
        if payload.get("cwd"):
            workspace = pathlib.Path(str(payload["cwd"]))

        tool_name = str(payload.get("tool_name") or payload.get("tool") or "")
        allowed_tools = set(rules_cfg.get("command_tools", []))
        write_tools = set(rules_cfg.get("write_tools", []))
        tool_input = payload.get("tool_input") or payload.get("input") or {}
        if not isinstance(tool_input, dict):
            return 0
        mode = resolve_mode(args.mode, rules_cfg)
        session_id = str(payload.get("session_id") or "")

        if tool_name and tool_name in write_tools:
            target = str(
                tool_input.get("file_path")
                or tool_input.get("filePath")
                or tool_input.get("path")
                or tool_input.get("notebook_path")
                or tool_input.get("target_file")
                or ""
            ).strip()
            hit = targets_protected_path(target, workspace, rules_cfg.get("protected_paths", [])) if target else None
            if not hit:
                return 0
            verdict = {
                "allowed": False,
                "rule_id": "protected-path-overwrite",
                "reason": f"Write/Edit target '{hit}' is a protected guard/config path.",
                "remediation": "Protected settings and guard scripts cannot be overwritten by the agent. Ask the user to edit them manually.",
            }
            command = f"{tool_name} {target}"[:160]
        else:
            if tool_name and tool_name not in allowed_tools:
                return 0
            command = str(tool_input.get("command") or tool_input.get("cmd") or "").strip()
            if not command:
                return 0
            verdict = evaluate_command(command, rules_cfg)

        if verdict["allowed"]:
            ledger.append_decision(
                workspace,
                {
                    "hook": "command_guard",
                    "session_id": session_id,
                    "tool_name": tool_name or "Bash",
                    "mode": mode,
                    "decision": "allow",
                    "rule_id": None,
                    "command_preview": command[:160],
                },
                rel_path=ledger_rel,
            )
            return 0

        concise_reason = f"[{verdict['rule_id']}] {verdict['reason']} Remediation: {verdict['remediation']}"
        if mode == "warn":
            ledger.append_decision(
                workspace,
                {
                    "hook": "command_guard",
                    "session_id": session_id,
                    "tool_name": tool_name or "Bash",
                    "mode": mode,
                    "decision": "warn",
                    "rule_id": verdict["rule_id"],
                    "command_preview": command[:160],
                },
                rel_path=ledger_rel,
            )
            out = {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "allow",
                    "additionalContext": f"[claude-guard WARN] {concise_reason}",
                }
            }
            sys.stdout.buffer.write((json.dumps(out, ensure_ascii=False) + "\n").encode("utf-8"))
            return 0

        # Block mode: exit 2 + standard Claude Code deny JSON + concise stderr
        ledger.append_decision(
            workspace,
            {
                "hook": "command_guard",
                "session_id": session_id,
                "tool_name": tool_name or "Bash",
                "mode": mode,
                "decision": "deny",
                "rule_id": verdict["rule_id"],
                "command_preview": command[:160],
            },
            rel_path=ledger_rel,
        )
        out = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": concise_reason,
            }
        }
        sys.stdout.buffer.write((json.dumps(out, ensure_ascii=False) + "\n").encode("utf-8"))
        sys.stderr.buffer.write((f"[claude-guard BLOCKED] {concise_reason}\n").encode("utf-8"))
        return 2
    except Exception as exc:
        ledger.append_decision(
            workspace,
            {
                "hook": "command_guard",
                "decision": "error",
                "reason": f"{type(exc).__name__}: {exc}",
            },
            rel_path=ledger_rel,
        )
        sys.stderr.buffer.write(
            f"[claude-guard] fail-open internal error: {type(exc).__name__}: {exc}\n".encode("utf-8")
        )
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
