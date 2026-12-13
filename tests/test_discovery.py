import json
import tempfile
import unittest
from pathlib import Path

from update.discovery import (
    _windows_batch_argv,
    discover_installed,
    discover_repositories,
    parse_brew_list,
    parse_cargo_install_list,
    parse_docker_ps_jsonlines,
    parse_dpkg_list,
    parse_go_version_m,
    parse_npm_list_json,
    parse_pip_list_json,
    parse_pnpm_list_json,
    parse_poetry_show_text,
)


class DiscoveryParserTests(unittest.TestCase):
    def test_npm_global_list_fixture(self) -> None:
        text = json.dumps({"dependencies": {"typescript": {"version": "5.9.3"}, "@scope/pkg": {"version": "1.0.0"}}})
        items = parse_npm_list_json(text)
        self.assertEqual({item["name"] for item in items}, {"typescript", "@scope/pkg"})
        self.assertTrue(all(item["confidence"] == "verified" for item in items))

    def test_pnpm_pip_and_poetry_fixtures(self) -> None:
        pnpm = parse_pnpm_list_json(json.dumps([{"name": "p", "dependencies": {"vitest": {"version": "^2.0.0"}}}]))
        self.assertEqual(pnpm[0]["observed_version"], "2.0.0")
        pip = parse_pip_list_json(json.dumps([{"name": "Requests", "version": "2.32.0"}]))
        self.assertEqual(pip[0]["id"], "pip:requests")
        poetry = parse_poetry_show_text("requests         2.32.0   HTTP library\nhttpx            0.28.0   Client\n")
        self.assertEqual([item["name"] for item in poetry], ["requests", "httpx"])

    def test_cargo_brew_dpkg_fixtures(self) -> None:
        cargo = parse_cargo_install_list("ripgrep v14.1.0:\n    rg\nfd v10.0.0:\n    fd\n")
        self.assertEqual([item["name"] for item in cargo], ["ripgrep", "fd"])
        self.assertEqual(cargo[0]["observed_version"], "14.1.0")
        brew = parse_brew_list("wget 1.24.5\njq 1.7\n")
        self.assertEqual(len(brew), 2)
        dpkg = parse_dpkg_list("curl\t8.5.0\tamd64\ngit\t2.43.0\tamd64\n")
        self.assertEqual(dpkg[1]["name"], "git")

    def test_go_version_m_and_docker(self) -> None:
        text = "bin/tool: go1.27.0\n\tpath\tcmd/tool\n\tmod\tgithub.com/example/tool\tv1.4.2\th1:abc=\n"
        item = parse_go_version_m(text, "tool")
        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item["observed_version"], "v1.4.2")
        docker = parse_docker_ps_jsonlines(json.dumps({"Names": "/web", "Image": "nginx:1.27"}) + "\n")
        self.assertEqual(docker[0]["kind"], "container")
        self.assertEqual(docker[0]["observed_version"], "1.27")

    def test_windows_batch_shims_are_wrapped_for_create_process(self) -> None:
        import sys

        if sys.platform != "win32":
            self.skipTest("windows only")
        wrapped = _windows_batch_argv(["npm", "list", "-g"])
        if wrapped and wrapped[0].lower().endswith("cmd.exe"):
            self.assertEqual(wrapped[1], "/c")
            self.assertTrue(wrapped[2].lower().endswith("npm.cmd") or wrapped[2].lower().endswith("npm.exe"))
            self.assertEqual(wrapped[3:], ["list", "-g"])
        else:
            self.assertEqual(wrapped, ["npm", "list", "-g"])

    def test_malformed_output_returns_empty_not_crash(self) -> None:
        self.assertEqual(parse_npm_list_json("{oops"), [])
        self.assertEqual(parse_pip_list_json("not json"), [])
        self.assertEqual(parse_docker_ps_jsonlines("{bad\n"), [])

    def test_discovery_with_fake_runner_missing_managers_is_read_only_report(self) -> None:
        def runner(argv: list[str], **kwargs: object) -> str:
            if argv[:2] == ["pip", "list"]:
                return json.dumps([{"name": "demo", "version": "1.0.0"}])
            if argv[:2] == ["python", "--version"]:
                return "Python 3.13.0"
            return ""

        result = discover_installed(
            runner=runner, which=lambda name: "x" if name in ("pip", "python") else None, platform="win32"
        )
        names = {item["name"] for item in result["records"]}
        self.assertIn("demo", names)
        self.assertIn("python", names)
        self.assertTrue(any("npm" in item for item in result["unsupported"]))

    def test_repository_scan_finds_git_root_without_remote(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo = root / "demo"
            (repo / ".git").mkdir(parents=True)

            def runner(argv: list[str], **kwargs: object) -> str:
                if "get-url" in argv:
                    return "https://user:pass@example.com/Owner/Demo.git\n"
                if "rev-parse" in argv and "HEAD" in argv and "--abbrev-ref" not in argv:
                    return "abcdef0123456789\n"
                if "--abbrev-ref" in argv:
                    return "main\n"
                if "status" in argv:
                    return ""
                return ""

            result = discover_repositories([root], runner=runner)
            self.assertEqual(len(result["records"]), 1)
            record = result["records"][0]
            self.assertEqual(record["kind"], "repository")
            self.assertEqual(record["observed_version"], "abcdef012345")
            self.assertNotIn("pass", json.dumps(record))


if __name__ == "__main__":
    unittest.main()
