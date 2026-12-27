"""Comprehensive unit & subprocess tests for Claude Guard & Undo (Suite #1)."""
from __future__ import annotations

import datetime
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

SKILL_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_ROOT / "scripts"))

import audit_ledger  # noqa: E402
import command_guard  # noqa: E402
import install_hooks  # noqa: E402
import ledger  # noqa: E402
import pre_edit_backup  # noqa: E402
import restore  # noqa: E402


class TestCommandGuard(unittest.TestCase):
    def setUp(self) -> None:
        self.rules = command_guard.load_rules()

    def test_blocks_catastrophic_rm(self) -> None:
        for cmd in ("rm -rf /", "rm -rf ~/", "rm -rf *", "rm -rf --no-preserve-root /tmp/x"):
            v = command_guard.evaluate_command(cmd, self.rules)
            self.assertFalse(v["allowed"], f"Should flag: {cmd}")

    def test_blocks_windows_and_powershell_deletes(self) -> None:
        for cmd in (
            "del /S /Q C:\\demo",
            "rmdir /s /q build",
            "Remove-Item -Recurse -Force C:\\",
            "python -c 'import shutil; shutil.rmtree(\"/tmp/a\")'",
        ):
            v = command_guard.evaluate_command(cmd, self.rules)
            self.assertFalse(v["allowed"], f"Should flag: {cmd}")

    def test_blocks_git_redlines(self) -> None:
        for cmd in (
            "git reset --hard HEAD~1",
            "git push --force origin main",
            "git push -f",
            "git add .",
            "git add -A",
            "git add --all",
            "git commit -a -m 'wip'",
            "git clean -fd",
        ):
            v = command_guard.evaluate_command(cmd, self.rules)
            self.assertFalse(v["allowed"], f"Should flag: {cmd}")

    def test_blocks_protected_path_deletion(self) -> None:
        for cmd in ("rm .env", "rm -rf .git", "Remove-Item .claude/settings.json"):
            v = command_guard.evaluate_command(cmd, self.rules)
            self.assertFalse(v["allowed"])
            self.assertEqual(v["rule_id"], "protected-path-delete")

    def test_allows_safe_commands_and_dotfile_explicit_add(self) -> None:
        for cmd in (
            "git status --short",
            "git add .env.example",
            "git add src/app.py tests/test_app.py",
            "git push --force-with-lease origin feat/test",
            'echo "never run rm -rf / in production"',
            "python -m unittest discover",
        ):
            v = command_guard.evaluate_command(cmd, self.rules)
            self.assertTrue(v["allowed"], f"Should allow: {cmd} (got {v})")

    def test_default_warn_mode_allows_with_additional_context_and_logs_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            payload = {
                "session_id": "sess-warn",
                "cwd": str(ws),
                "tool_name": "Bash",
                "tool_input": {"command": "git reset --hard HEAD"},
            }
            proc = subprocess.run(
                [sys.executable, str(SKILL_ROOT / "scripts" / "command_guard.py")],
                input=json.dumps(payload).encode("utf-8"),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self.assertEqual(proc.returncode, 0)
            out = json.loads(proc.stdout.decode("utf-8"))
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "allow")
            self.assertIn("git-reset-hard", out["hookSpecificOutput"]["additionalContext"])
            rows, bad = ledger.read_ledger(ws / ".agent-guard" / "decisions.jsonl")
            self.assertEqual(bad, 0)
            self.assertEqual(rows[-1]["decision"], "warn")

    def test_block_mode_exits_2_with_deny_json_and_utf8_unicode_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            # Non-ASCII UTF-8 filename verifies binary stdin decoding on Windows
            payload = {
                "session_id": "sess-blk",
                "cwd": str(ws),
                "tool_name": "Bash",
                "tool_input": {"command": "rm -rf .env && echo caf\u00e9"},
            }
            proc = subprocess.run(
                [sys.executable, str(SKILL_ROOT / "scripts" / "command_guard.py"), "--mode", "block"],
                input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self.assertEqual(proc.returncode, 2)
            out = json.loads(proc.stdout.decode("utf-8"))
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertIn("protected-path-delete", proc.stderr.decode("utf-8"))
            rows, _ = ledger.read_ledger(ws / ".agent-guard" / "decisions.jsonl")
            self.assertEqual(rows[-1]["decision"], "deny")

    def test_fail_open_on_malformed_stdin(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proc = subprocess.run(
                [sys.executable, str(SKILL_ROOT / "scripts" / "command_guard.py"), "--mode", "block"],
                input=b"{not-valid-json",
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=td,
            )
            self.assertEqual(proc.returncode, 0)

    def test_bom_prefixed_stdin_is_still_evaluated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "rm -rf /"}}).encode("utf-8")
            proc = subprocess.run(
                [sys.executable, str(SKILL_ROOT / "scripts" / "command_guard.py"), "--mode", "block"],
                input=b"\xef\xbb\xbf" + payload,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=td,
            )
            self.assertEqual(proc.returncode, 2)
            out = json.loads(proc.stdout.decode("utf-8"))
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")


    def test_write_tool_cannot_overwrite_protected_settings(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            (ws / ".claude").mkdir()
            payload = json.dumps(
                {"tool_name": "Write", "cwd": str(ws), "tool_input": {"file_path": str(ws / ".claude" / "settings.json")}}
            ).encode("utf-8")
            proc = subprocess.run(
                [sys.executable, str(SKILL_ROOT / "scripts" / "command_guard.py"), "--mode", "block"],
                input=payload,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self.assertEqual(proc.returncode, 2)
            out = json.loads(proc.stdout.decode("utf-8"))
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
            rows, _ = ledger.read_ledger(ws / ".agent-guard" / "decisions.jsonl")
            self.assertEqual(rows[-1]["rule_id"], "protected-path-overwrite")

    def test_gbk_encoded_stdin_is_decoded_without_replacement_chars(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cmd = "rm -rf / && echo \u3000"
            payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}}, ensure_ascii=False).encode("gb18030")
            proc = subprocess.run(
                [sys.executable, str(SKILL_ROOT / "scripts" / "command_guard.py"), "--mode", "block"],
                input=payload,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=td,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("catastrophic-posix-rm", proc.stderr.decode("utf-8"))


class TestPreEditBackupAndRestore(unittest.TestCase):
    def setUp(self) -> None:
        self.rules = pre_edit_backup.load_rules()

    def test_backs_up_protected_file_and_prunes_per_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            env_f = ws / ".env"
            env_f.write_text("API_MODE=dev\n", encoding="utf-8")
            rules = json.loads(json.dumps(self.rules))
            rules["backup_retention"]["keep_per_file"] = 2

            base = datetime.datetime.now().replace(microsecond=0) - datetime.timedelta(minutes=5)
            for i in range(4):
                res = pre_edit_backup.backup_file_if_needed(
                    env_f, ws, rules, now=base + datetime.timedelta(seconds=i * 10)
                )
                self.assertTrue(res["backed_up"])
                self.assertEqual(res["trigger"], "protected")

            baks = list((ws / ".agent-guard-backups").rglob("*.bak"))
            self.assertEqual(len(baks), 2)

    def test_dual_threshold_hard_day_floor_emits_alert(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            f1 = ws / ".env"
            f1.write_text("K=1\n", encoding="utf-8")
            rules = json.loads(json.dumps(self.rules))
            rules["backup_retention"]["keep_per_file"] = 10
            rules["backup_retention"]["keep_total_max"] = 2
            rules["backup_retention"]["keep_total_days"] = 7

            now = datetime.datetime.now().replace(microsecond=0)
            for i in range(3):
                res = pre_edit_backup.backup_file_if_needed(
                    f1, ws, rules, now=now - datetime.timedelta(hours=i + 1)
                )
            self.assertTrue(res["prune"]["cap_alert"])
            self.assertTrue((ws / ".agent-guard-backups" / "backup-cap-alert.txt").exists())

    def test_bash_mutating_command_snapshots_existing_file_and_restores(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            target = ws / "caf\u00e9_notes.txt"
            target.write_text("original content\n", encoding="utf-8")

            payload = {
                "session_id": "sess-bash",
                "cwd": str(ws),
                "tool_name": "Bash",
                "tool_input": {"command": 'echo "wiped" > caf\u00e9_notes.txt'},
            }
            proc = subprocess.run(
                [sys.executable, str(SKILL_ROOT / "scripts" / "pre_edit_backup.py")],
                input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self.assertEqual(proc.returncode, 0)

            # Simulate overwrite, verify dry-run does not touch file, then apply restore
            target.write_text("wiped\n", encoding="utf-8")
            snaps = restore.list_snapshots(target, ws, self.rules)
            self.assertEqual(len(snaps), 1)

            dry = restore.restore_file(target, ws, self.rules, index=0, apply=False)
            self.assertFalse(dry["restored"])
            self.assertEqual(target.read_text(encoding="utf-8"), "wiped\n")

            applied = restore.restore_file(target, ws, self.rules, index=0, apply=True)
            self.assertTrue(applied["restored"])
            self.assertEqual(target.read_text(encoding="utf-8"), "original content\n")
            self.assertTrue(pathlib.Path(applied["safety_backup"]).is_file())

    def test_backs_up_dirty_git_file_outside_protected_list(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            subprocess.run(["git", "-C", str(ws), "init"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
            subprocess.run(["git", "-C", str(ws), "config", "user.email", "test@example.com"], check=True)
            subprocess.run(["git", "-C", str(ws), "config", "user.name", "Test"], check=True)
            src = ws / "app.py"
            src.write_text("v = 1\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(ws), "add", "app.py"], check=True)
            subprocess.run(["git", "-C", str(ws), "commit", "-m", "init"], stdout=subprocess.PIPE, check=True)

            self.assertFalse(pre_edit_backup.backup_file_if_needed(src, ws, self.rules)["backed_up"])
            src.write_text("v = 2\n", encoding="utf-8")
            r_dirty = pre_edit_backup.backup_file_if_needed(src, ws, self.rules)
            self.assertTrue(r_dirty["backed_up"])
            self.assertEqual(r_dirty["trigger"], "dirty_git")


    def test_installer_registers_powershell_and_write_tool_guards(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            rc = install_hooks.main(["--project-dir", str(ws), "--apply"])
            self.assertEqual(rc, 0)
            cfg = json.loads((ws / ".claude" / "settings.json").read_text(encoding="utf-8"))
            entries = cfg["hooks"]["PreToolUse"]
            matchers = [e.get("matcher") for e in entries]
            self.assertIn("Bash|PowerShell", matchers)
            write_entry = next(e for e in entries if e.get("matcher") == "Write|Edit|MultiEdit|NotebookEdit")
            cmds = " ".join(h.get("command", "") for h in write_entry["hooks"])
            self.assertIn("command_guard.py", cmds)
            self.assertIn("pre_edit_backup.py", cmds)


class TestInstallAndAudit(unittest.TestCase):
    def test_lossless_merge_backup_and_idempotent_uninstall_claude(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            settings = ws / ".claude" / "settings.json"
            settings.parent.mkdir(parents=True)
            user_hook = {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo user-custom-hook"}]}
            settings.write_text(json.dumps({"hooks": {"PreToolUse": [user_hook]}}, indent=2), encoding="utf-8")

            # Dry-run writes nothing
            self.assertEqual(install_hooks.main(["--project-dir", str(ws), "--dry-run"]), 0)
            self.assertEqual(len(json.loads(settings.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]), 1)

            # Apply creates backup and preserves user hook
            self.assertEqual(install_hooks.main(["--project-dir", str(ws), "--mode", "warn", "--apply"]), 0)
            self.assertTrue(list(settings.parent.glob("settings.json.bak-*")))
            entries = json.loads(settings.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
            self.assertEqual(len(entries), 3)
            self.assertEqual(entries[0], user_hook)

            # Re-apply with --mode block updates in-place (no duplicates)
            self.assertEqual(install_hooks.main(["--project-dir", str(ws), "--mode", "block", "--apply"]), 0)
            entries2 = json.loads(settings.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
            self.assertEqual(len(entries2), 3)
            self.assertIn("--mode block", json.dumps(entries2))

            # Uninstall removes only our hooks, leaving user hook intact; second uninstall is idempotent
            self.assertEqual(install_hooks.main(["--project-dir", str(ws), "--uninstall"]), 0)
            entries3 = json.loads(settings.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
            self.assertEqual(entries3, [user_hook])
            self.assertEqual(install_hooks.main(["--project-dir", str(ws), "--uninstall"]), 0)

    def test_audit_ledger_reads_real_events_and_passes_hook_lint(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            payload = {
                "session_id": "sess-audit",
                "cwd": str(ws),
                "tool_name": "Bash",
                "tool_input": {"command": "git status"},
            }
            subprocess.run(
                [sys.executable, str(SKILL_ROOT / "scripts" / "command_guard.py")],
                input=json.dumps(payload).encode("utf-8"),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=True,
            )
            report = audit_ledger.audit_workspace(ws)
            self.assertEqual(report["status"], "OK")
            self.assertEqual(report["tally"]["allow"], 1)
            self.assertEqual(report["hook_lint_issues"], [])


if __name__ == "__main__":
    unittest.main()
