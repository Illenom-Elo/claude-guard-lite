"""Unit & subprocess tests for Claude Stop-Gate (Suite #2)."""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

SKILL_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_ROOT / "scripts"))

import install_hooks  # noqa: E402
import stop_gate  # noqa: E402
import verify_handoff  # noqa: E402


class TestClaudeStopGate(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = pathlib.Path(self.tmp.name)
        subprocess.run(["git", "-C", str(self.ws), "init"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
        subprocess.run(["git", "-C", str(self.ws), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.ws), "config", "user.name", "T"], check=True)
        (self.ws / "app.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.ws), "add", "app.py"], check=True)
        subprocess.run(["git", "-C", str(self.ws), "commit", "-m", "init"], stdout=subprocess.PIPE, check=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write_cfg(self, verify_cmd: str, **extra) -> None:
        cfg_p = self.ws / ".claude" / "stop-gate.json"
        cfg_p.parent.mkdir(parents=True, exist_ok=True)
        data = {"enabled": True, "verify_command": verify_cmd, "timeout_sec": 10, "max_strikes": 2, "block_on_unknown": False, "skip_when_git_clean": False, "max_total_blocks": 5}
        data.update(extra)
        cfg_p.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def _run_hook(self, payload: dict) -> dict:
        proc = subprocess.run(
            [sys.executable, str(SKILL_ROOT / "scripts" / "stop_gate.py")],
            input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.assertEqual(proc.returncode, 0)
        return json.loads(proc.stdout.decode("utf-8"))

    def test_bom_prefixed_stdin_is_still_evaluated(self) -> None:
        self._write_cfg(f'"{sys.executable}" -c "import sys; sys.exit(1)"')
        payload = json.dumps({"session_id": "s-bom", "cwd": str(self.ws), "stop_hook_active": False}).encode("utf-8")
        proc = subprocess.run(
            [sys.executable, str(SKILL_ROOT / "scripts" / "stop_gate.py")],
            input=b"\xef\xbb\xbf" + payload,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.assertEqual(proc.returncode, 0)
        out = json.loads(proc.stdout.decode("utf-8"))
        self.assertEqual(out.get("decision"), "block")

    def test_clean_worktree_allows_silently_by_default(self) -> None:
        cfg_p = self.ws / ".claude" / "stop-gate.json"
        cfg_p.parent.mkdir(parents=True, exist_ok=True)
        cfg_p.write_text(json.dumps({"enabled": True, "verify_command": f'"{sys.executable}" -c "import sys; sys.exit(1)"'}), encoding="utf-8")
        out = self._run_hook({"session_id": "s-clean", "cwd": str(self.ws), "stop_hook_active": False})
        self.assertEqual(out, {})

    def test_total_blocks_cap_hands_back_to_human(self) -> None:
        self._write_cfg(f'"{sys.executable}" -c "import sys; sys.exit(1)"', max_strikes=99, max_total_blocks=2, skip_when_git_clean=False)
        base = {"session_id": "s-cap", "cwd": str(self.ws), "stop_hook_active": True, "last_assistant_message": "v1"}
        r1 = self._run_hook(base)
        r2 = self._run_hook(base)
        r3 = self._run_hook(base)
        self.assertEqual(r1.get("decision"), "block")
        self.assertEqual(r2.get("decision"), "block")
        self.assertEqual(r3, {})

    def test_no_config_allows_silently(self) -> None:
        out = self._run_hook({"session_id": "s0", "cwd": str(self.ws), "stop_hook_active": False})
        self.assertEqual(out, {})

    def test_pass_command_allows_stop_and_writes_receipt(self) -> None:
        self._write_cfg(f'"{sys.executable}" -c "print(\'ALL GREEN\')"')
        out = self._run_hook(
            {"session_id": "s-pass", "cwd": str(self.ws), "stop_hook_active": False, "last_assistant_message": "Done."}
        )
        self.assertEqual(out, {})
        st = json.loads((self.ws / ".claude" / "stop-gate-state" / "s-pass.json").read_text(encoding="utf-8"))
        self.assertEqual(st["status"], "passed")
        self.assertEqual(st["last_verify"]["state"], "PASS")

    def test_fail_command_blocks_with_native_decision_block(self) -> None:
        self._write_cfg(f'"{sys.executable}" -c "import sys; print(\'AssertionError: expected 1\'); sys.exit(1)"')
        out = self._run_hook(
            {
                "session_id": "s-fail",
                "cwd": str(self.ws),
                "stop_hook_active": False,
                "last_assistant_message": "Edited caf\u00e9 handler.",
            }
        )
        self.assertEqual(out["decision"], "block")
        self.assertIn("FAIL (rc=1)", out["reason"])
        self.assertIn("AssertionError", out["reason"])

    def test_unknown_command_recorded_explicitly_not_coerced_to_pass(self) -> None:
        self._write_cfg("nonexistent_binary_xyz_99999 --check", block_on_unknown=False)
        out = self._run_hook({"session_id": "s-unk", "cwd": str(self.ws), "stop_hook_active": False})
        self.assertEqual(out, {})
        st = json.loads((self.ws / ".claude" / "stop-gate-state" / "s-unk.json").read_text(encoding="utf-8"))
        self.assertEqual(st["last_verify"]["state"], "UNKNOWN")

    def test_stop_hook_active_stall_circuit_breaker_prevents_infinite_loop(self) -> None:
        self._write_cfg(f'"{sys.executable}" -c "import sys; sys.exit(1)"', max_strikes=2)
        base_payload = {
            "session_id": "s-loop",
            "cwd": str(self.ws),
            "last_assistant_message": "Trying same thing",
        }
        # Initial block (stop_hook_active=False, strike 0)
        r0 = self._run_hook({**base_payload, "stop_hook_active": False})
        self.assertEqual(r0["decision"], "block")
        # Strike 1 with stop_hook_active=True and zero git/message change -> still blocks with warning
        r1 = self._run_hook({**base_payload, "stop_hook_active": True})
        self.assertEqual(r1["decision"], "block")
        self.assertIn("strike 1/2", r1["reason"])
        # Strike 2 with zero change -> circuit breaker trips and returns {} to break infinite loop
        r2 = self._run_hook({**base_payload, "stop_hook_active": True})
        self.assertEqual(r2, {})
        st = json.loads((self.ws / ".claude" / "stop-gate-state" / "s-loop.json").read_text(encoding="utf-8"))
        self.assertEqual(st["status"], "paused_need_human")

    def test_real_git_diff_change_resets_strikes(self) -> None:
        self._write_cfg(f'"{sys.executable}" -c "import sys; sys.exit(1)"', max_strikes=2)
        self._run_hook({"session_id": "s-git", "cwd": str(self.ws), "stop_hook_active": False, "last_assistant_message": "v1"})
        self._run_hook({"session_id": "s-git", "cwd": str(self.ws), "stop_hook_active": True, "last_assistant_message": "v1"})
        # Modify real tracked file -> git diff hash changes -> strikes reset to 0
        (self.ws / "app.py").write_text("x = 2\n", encoding="utf-8")
        r = self._run_hook({"session_id": "s-git", "cwd": str(self.ws), "stop_hook_active": True, "last_assistant_message": "v1"})
        self.assertEqual(r["decision"], "block")
        st = json.loads((self.ws / ".claude" / "stop-gate-state" / "s-git.json").read_text(encoding="utf-8"))
        self.assertEqual(st["strike_count"], 0)

    def test_transcript_path_fallback_extracts_last_assistant_message(self) -> None:
        tp = self.ws / "transcript.jsonl"
        tp.write_text(
            json.dumps({"role": "user", "content": "hi"}) + "\n" +
            json.dumps({"role": "assistant", "content": [{"type": "text", "text": "Final summary"}]}) + "\n",
            encoding="utf-8",
        )
        msg = stop_gate.extract_last_assistant_message({"transcript_path": str(tp)})
        self.assertEqual(msg, "Final summary")

    def test_fail_open_on_malformed_stdin(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SKILL_ROOT / "scripts" / "stop_gate.py")],
            input=b"{broken-json",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout.decode("utf-8")), {})

    def test_install_lossless_merge_and_idempotent_uninstall(self) -> None:
        settings = self.ws / ".claude" / "settings.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        user_stop = {"hooks": [{"type": "command", "command": "echo existing-stop"}]}
        settings.write_text(json.dumps({"hooks": {"Stop": [user_stop]}}, indent=2), encoding="utf-8")

        self.assertEqual(
            install_hooks.main(
                ["--project-dir", str(self.ws), "--with-stop-gate", "--include-subagent-stop", "--verify-cmd", "pytest", "--apply"]
            ),
            0,
        )
        cfg = json.loads(settings.read_text(encoding="utf-8"))
        self.assertEqual(len(cfg["hooks"]["PreToolUse"]), 2)
        self.assertEqual(len(cfg["hooks"]["Stop"]), 2)
        self.assertEqual(cfg["hooks"]["Stop"][0], user_stop)
        self.assertEqual(len(cfg["hooks"]["SubagentStop"]), 1)
        self.assertTrue((self.ws / ".claude" / "stop-gate.json").is_file())

        # Uninstall removes PreToolUse + Stop + SubagentStop own hooks while preserving existing user Stop hook
        self.assertEqual(install_hooks.main(["--project-dir", str(self.ws), "--uninstall"]), 0)
        cfg2 = json.loads(settings.read_text(encoding="utf-8"))
        self.assertEqual(cfg2["hooks"]["PreToolUse"], [])
        self.assertEqual(cfg2["hooks"]["Stop"], [user_stop])
        self.assertEqual(cfg2["hooks"]["SubagentStop"], [])

    def test_fixture_date_scanner_flags_hardcoded_dates(self) -> None:
        bad = self.ws / "fixture.json"
        bad.write_text('{"day": "2026-05-01"}\n', encoding="utf-8")
        self.assertEqual(verify_handoff.check_fixture_dates([bad])["state"], "FAIL")


if __name__ == "__main__":
    unittest.main()
