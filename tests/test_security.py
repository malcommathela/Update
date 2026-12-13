import unittest
from pathlib import Path

from update import records as rec
from update.discovery import scrub_env


class SecurityTests(unittest.TestCase):
    def test_no_shell_true_anywhere_in_core(self) -> None:
        core = Path(__file__).resolve().parents[1] / "update"
        offenders: list[str] = []
        for path in core.glob("*.py"):
            text = path.read_text(encoding="utf-8")
            if "shell=True" in text or "shell = True" in text:
                offenders.append(path.name)
            if "os.system(" in text or "eval(" in text:
                offenders.append(path.name)
        self.assertEqual(offenders, [])

    def test_secret_environment_is_scrubbed_before_commands(self) -> None:
        env = scrub_env({"PATH": "/bin", "GITHUB_TOKEN": "abc", "MY_API_KEY": "xyz", "NORMAL": "1"})
        self.assertNotIn("GITHUB_TOKEN", env)
        self.assertNotIn("MY_API_KEY", env)
        self.assertEqual(env.get("NORMAL"), "1")

    def test_records_redact_secret_keys_and_nested_urls(self) -> None:
        event = rec.make_maintenance(
            component_id="npm:demo",
            action="update",
            outcome="failed",
            approval={"explicit": True, "token": "should-not-persist"},
            reason="see https://user:pass@example.com/x",
        )
        import json

        encoded = json.dumps(event)
        self.assertNotIn("should-not-persist", encoded)
        self.assertNotIn("pass@", encoded)

    def test_no_real_paths_in_templates(self) -> None:
        root = Path(__file__).resolve().parents[1]
        templates = root / "_templates"
        if templates.is_dir():
            for path in templates.glob("*.json"):
                text = path.read_text(encoding="utf-8")
                self.assertNotIn("C:\\Users", text)
                self.assertNotIn("/home/", text)


if __name__ == "__main__":
    unittest.main()
