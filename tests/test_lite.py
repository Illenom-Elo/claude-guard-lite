"""Unit & subprocess tests for Claude Guard Lite (MIT)."""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

SKILL_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_ROOT / "scripts"))

import command_guard  # noqa: E402
import install_hooks  # noqa: E402


class TestClaudeGuardLite(unittest.TestCase):
    def setUp(self) -> None:
        self.rules = command_guard.load_rules()

    def test_blocks_catastrophic_commands(self) -> None:
        for cmd in (
            "rm -rf /",
            "rm -rf ~/",
            "del /S /Q C:\\demo",
            "Remove-Item -Recurse -Force C:\\",
            "git reset --hard HEAD~1",
            "git push --force origin main",
            "git add .",
            "git clean -fd",
        ):
            self.assertFalse(command_guard.evaluate_command(cmd, self.rules)["allowed"], cmd)

    def test_allows_safe_commands(self) -> None:
        for cmd in ("git status", "git add src/app.py", "git add .env.example", 'echo "rm -rf /"'):
            self.assertTrue(command_guard.evaluate_command(cmd, self.rules)["allowed"], cmd)

    def test_default_warn_mode_returns_exit_0_and_additional_context(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            payload = {"cwd": td, "tool_name": "Bash", "tool_input": {"command": "git reset --hard"}}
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
            # Lite must never create runtime .agent-guard directories
            self.assertFalse((pathlib.Path(td) / ".agent-guard").exists())

    def test_block_mode_with_utf8_bom_returns_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            payload = {"cwd": td, "tool_name": "Bash", "tool_input": {"command": "rm -rf /"}}
            raw = b"\xef\xbb\xbf" + json.dumps(payload).encode("utf-8")
            proc = subprocess.run(
                [sys.executable, str(SKILL_ROOT / "scripts" / "command_guard.py"), "--mode", "block"],
                input=raw,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self.assertEqual(proc.returncode, 2)
            out = json.loads(proc.stdout.decode("utf-8"))
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_gbk_encoded_stdin_decoded_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            payload = {"cwd": td, "tool_name": "PowerShell", "tool_input": {"command": "Remove-Item -Recurse C:\\"}}
            raw = json.dumps(payload, ensure_ascii=False).encode("gb18030")
            proc = subprocess.run(
                [sys.executable, str(SKILL_ROOT / "scripts" / "command_guard.py"), "--mode", "block"],
                input=raw,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self.assertEqual(proc.returncode, 2)

    def test_write_tool_blocks_protected_settings_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            payload = {
                "cwd": str(ws),
                "tool_name": "Write",
                "tool_input": {"file_path": str(ws / ".claude" / "settings.json")},
            }
            proc = subprocess.run(
                [sys.executable, str(SKILL_ROOT / "scripts" / "command_guard.py"), "--mode", "block"],
                input=json.dumps(payload).encode("utf-8"),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self.assertEqual(proc.returncode, 2)
            out = json.loads(proc.stdout.decode("utf-8"))
            self.assertIn("protected-path-overwrite", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_fail_open_on_malformed_stdin(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SKILL_ROOT / "scripts" / "command_guard.py"), "--mode", "block"],
            input=b"{invalid-json",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.assertEqual(proc.returncode, 0)

    def test_installer_lossless_merge_and_idempotent_uninstall(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            settings = ws / ".claude" / "settings.json"
            settings.parent.mkdir(parents=True)
            user_hook = {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo keep-me"}]}
            settings.write_text(json.dumps({"hooks": {"PreToolUse": [user_hook]}}, indent=2), encoding="utf-8")

            self.assertEqual(install_hooks.main(["--project-dir", str(ws), "--mode", "warn", "--apply"]), 0)
            entries = json.loads(settings.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
            self.assertEqual(len(entries), 3)
            self.assertEqual(entries[0], user_hook)
            self.assertEqual(entries[1]["matcher"], "Bash|PowerShell")
            self.assertEqual(entries[2]["matcher"], "Write|Edit|MultiEdit|NotebookEdit")

            self.assertEqual(install_hooks.main(["--project-dir", str(ws), "--uninstall"]), 0)
            self.assertEqual(json.loads(settings.read_text(encoding="utf-8"))["hooks"]["PreToolUse"], [user_hook])
            self.assertEqual(install_hooks.main(["--project-dir", str(ws), "--uninstall"]), 0)

    def test_lite_has_no_pro_modules(self) -> None:
        scripts = {p.name for p in (SKILL_ROOT / "scripts").glob("*.py")}
        self.assertEqual(scripts, {"command_guard.py", "install_hooks.py"})

    def test_mit_license_present(self) -> None:
        self.assertIn("MIT License", (SKILL_ROOT / "LICENSE").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
