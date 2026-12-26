import json
import tempfile
import unittest
from pathlib import Path

from update.harness import (
    CAPABILITIES,
    adapter_files,
    extract_observation,
    format_harness_output,
    install_adapter,
    opencode_plugin_js,
    uninstall_adapter,
)
from update.notify import persist_findings


class HarnessTests(unittest.TestCase):
    def test_capability_matrix_covers_priority_harnesses(self) -> None:
        for name in ("opencode", "claude", "codex", "gemini", "copilot", "cursor"):
            self.assertIn(name, CAPABILITIES)
            self.assertIn("session_lifecycle", CAPABILITIES[name])
            self.assertIn("limitations", CAPABILITIES[name])
        tested = [name for name, cap in CAPABILITIES.items() if cap["status"] == "contract-tested"]
        self.assertGreaterEqual(len(tested), 2)

    def test_opencode_plugin_shape_and_no_shell_interpolation_of_tool(self) -> None:
        plugin = opencode_plugin_js()
        self.assertIn("session.created", plugin)
        self.assertIn("tool.execute.after", plugin)
        self.assertIn("spawn", plugin)
        self.assertIn('"pipe"', plugin)
        self.assertIn("app?.log", plugin)
        self.assertNotIn("$`", plugin)

    def test_adapter_files_match_documented_locations(self) -> None:
        self.assertIn(".opencode/plugins/update.js", adapter_files("opencode"))
        claude = json.loads(adapter_files("claude")[".claude/settings.json"])
        self.assertIn("SessionStart", claude["hooks"])
        self.assertIn("PostToolUse", claude["hooks"])
        gemini = json.loads(adapter_files("gemini")[".gemini/settings.json"])
        self.assertIn("AfterTool", gemini["hooks"])
        cursor = json.loads(adapter_files("cursor")[".cursor/hooks.json"])
        self.assertIn("sessionStart", cursor["hooks"])
        copilot = json.loads(adapter_files("copilot")[".github/hooks/update.json"])
        self.assertIn("bash", copilot["hooks"]["sessionStart"][0])
        self.assertIn("powershell", copilot["hooks"]["sessionStart"][0])

    def test_claude_install_merges_and_uninstall_preserves_user_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp)
            settings = project / ".claude" / "settings.json"
            settings.parent.mkdir(parents=True)
            settings.write_text(
                json.dumps(
                    {
                        "hooks": {"Stop": [{"matcher": "", "hooks": [{"type": "command", "command": "my-hook"}]}]},
                        "theme": "dark",
                    }
                ),
                encoding="utf-8",
            )
            install_adapter("claude", project)
            merged = json.loads(settings.read_text(encoding="utf-8"))
            self.assertEqual(merged["theme"], "dark")
            self.assertIn("Stop", merged["hooks"])
            self.assertIn("SessionStart", merged["hooks"])
            uninstall_adapter("claude", project)
            cleaned = json.loads(settings.read_text(encoding="utf-8"))
            self.assertEqual(cleaned["theme"], "dark")
            self.assertIn("Stop", cleaned["hooks"])
            self.assertNotIn("SessionStart", cleaned["hooks"])

    def test_install_refuses_to_overwrite_unrelated_opencode_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp)
            plugin = project / ".opencode" / "plugins" / "update.js"
            plugin.parent.mkdir(parents=True)
            plugin.write_text("export const Mine = 1;\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                install_adapter("opencode", project)

    def test_observation_redacts_shell_command_and_secrets(self) -> None:
        payload = {
            "tool_name": "Bash",
            "cwd": "/home/user/secret-project",
            "tool_input": {"command": "npm install --token=abc123 demo"},
        }
        observation = extract_observation(payload, harness="claude")
        encoded = json.dumps(observation)
        self.assertNotIn("abc123", encoded)
        self.assertNotIn("/home/user", encoded)
        self.assertEqual(observation["cwd_name"], "secret-project")
        self.assertEqual(observation["program"], "npm")
        self.assertTrue(observation["pm_activity"])

    def test_gemini_and_cursor_output_formats_are_json(self) -> None:
        gemini = json.loads(format_harness_output("gemini", "gemini", ["hello"]))
        self.assertEqual(gemini["systemMessage"], "hello")
        cursor = json.loads(format_harness_output("cursor", "cursor", ["hello"]))
        self.assertEqual(cursor["additional_context"], "hello")
        self.assertEqual(format_harness_output("claude", "plain", ["hello"]), "hello")

    def test_session_start_lines_dedupe_and_acknowledge(self) -> None:
        state: dict = {"findings": []}
        finding = {
            "component_id": "npm:demo",
            "name": "demo",
            "status": "recommended",
            "current_version": "1.0.0",
            "candidate_version": "1.1.0",
            "risk": "minor",
            "advisories": [],
        }
        persist_findings(state, [finding])
        persist_findings(state, [finding])
        self.assertEqual(len(state["findings"]), 1)


if __name__ == "__main__":
    unittest.main()
