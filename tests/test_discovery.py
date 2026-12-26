import json
import tempfile
import unittest
from pathlib import Path

from update.discovery import (
    DiscoveryCommandError,
    _windows_batch_argv,
    discover_installed,
    discover_repositories,
    discover_scoop,
    discover_winget,
    parse_brew_list,
    parse_cargo_install_list,
    parse_docker_ps_jsonlines,
    parse_dpkg_list,
    parse_go_version_m,
    parse_npm_list_json,
    parse_pip_list_json,
    parse_pnpm_list_json,
    parse_poetry_show_text,
    parse_scoop_export_json,
    parse_winget_export_json,
)

WINGET_EXPORT = {
    "Sources": [
        {
            "SourceDetails": {"Name": "msstore", "Type": "Microsoft.Store"},
            "Packages": [
                {"PackageIdentifier": "Microsoft.VisualStudioCode", "Version": "9.9.9"},
                {"PackageIdentifier": "9EXAMPLE", "Version": "2.0.0"},
            ],
        },
        {
            "SourceDetails": {"Name": "winget", "Type": "Microsoft.PreIndexed.Package"},
            "Packages": [
                {"PackageIdentifier": "Microsoft.VisualStudioCode", "Version": "1.100.0"},
                {"PackageIdentifier": "Albion.Online", "Version": "Unknown"},
                {"PackageIdentifier": "No.Version"},
                {"Version": "1.0.0"},
            ],
        },
    ]
}

SCOOP_EXPORT = {
    "buckets": [
        {"Name": "main", "Source": "https://github.com/ScoopInstaller/Main.git"},
        {"Name": "custom", "Source": "https://gitlab.com/example/bucket.git"},
    ],
    "apps": [
        {"Name": "git", "Version": "2.44.0", "Source": "main"},
        {"Name": "customtool", "Version": "0.3.0", "Source": "custom"},
        {"Name": "globaltool", "Version": "4.0.0", "Source": "main", "Info": "Global install"},
        {"Name": "versionless", "Source": "main"},
        {"Version": "1.0.0", "Source": "main"},
    ],
}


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
        self.assertEqual(parse_winget_export_json("{oops"), [])
        self.assertEqual(parse_winget_export_json('["not", "an", "object"]'), [])
        self.assertEqual(parse_scoop_export_json("not json"), [])
        self.assertEqual(parse_scoop_export_json('{"apps": "nope"}'), [])

    def test_winget_and_scoop_export_fixtures(self) -> None:
        winget_items = parse_winget_export_json(json.dumps(WINGET_EXPORT))
        by_name = {item["name"]: item for item in winget_items}
        self.assertEqual(by_name["Microsoft.VisualStudioCode"]["observed_version"], "1.100.0")
        self.assertEqual(by_name["Microsoft.VisualStudioCode"]["ecosystem"], "winget")
        self.assertEqual(
            by_name["Microsoft.VisualStudioCode"]["source"],
            {"kind": "winget-pkgs", "id": "Microsoft.VisualStudioCode"},
        )
        self.assertIsNone(by_name["Albion.Online"]["observed_version"])
        self.assertEqual(by_name["Albion.Online"]["confidence"], "unknown")
        self.assertIsNone(by_name["No.Version"]["observed_version"])
        self.assertIsNone(by_name["9EXAMPLE"]["source"])
        self.assertNotIn("1.0.0", by_name)

        scoop_items = parse_scoop_export_json(json.dumps(SCOOP_EXPORT))
        scoop_by_name = {item["name"]: item for item in scoop_items}
        self.assertEqual(set(scoop_by_name), {"git", "customtool", "globaltool", "versionless"})
        self.assertTrue(scoop_by_name["globaltool"]["evidence"]["global"])
        self.assertFalse(scoop_by_name["git"]["evidence"]["global"])
        self.assertEqual(scoop_by_name["git"]["observed_version"], "2.44.0")
        self.assertEqual(scoop_by_name["git"]["evidence"]["bucket"], "main")
        self.assertEqual(
            scoop_by_name["git"]["source"],
            {"kind": "scoop-bucket", "id": "https://github.com/ScoopInstaller/Main.git"},
        )
        self.assertEqual(
            scoop_by_name["customtool"]["evidence"]["bucket_source"], "https://gitlab.com/example/bucket.git"
        )
        self.assertIsNone(scoop_by_name["versionless"]["observed_version"])
        self.assertEqual(scoop_by_name["versionless"]["confidence"], "unknown")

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

    def test_windows_export_wrappers_reject_empty_and_malformed_output(self) -> None:
        with self.assertRaises(DiscoveryCommandError):
            discover_winget(runner=lambda argv, **kwargs: "")
        with self.assertRaises(DiscoveryCommandError):
            discover_scoop(runner=lambda argv, **kwargs: "")
        with self.assertRaises(DiscoveryCommandError):
            discover_scoop(runner=lambda argv, **kwargs: "{oops")

        def malformed_winget(argv: list[str], **kwargs: object) -> str:
            Path(argv[argv.index("-o") + 1]).write_text("{oops", encoding="utf-8")
            return ""

        with self.assertRaises(DiscoveryCommandError):
            discover_winget(runner=malformed_winget)

        def empty_winget(argv: list[str], **kwargs: object) -> str:
            Path(argv[argv.index("-o") + 1]).write_text('{"Sources": []}', encoding="utf-8")
            return ""

        self.assertEqual(discover_winget(runner=empty_winget), [])
        self.assertEqual(discover_scoop(runner=lambda argv, **kwargs: '{"apps": []}'), [])

    def test_windows_discovery_uses_winget_export_file_and_scoop_export(self) -> None:
        seen: list[list[str]] = []

        def runner(argv: list[str], **kwargs: object) -> str:
            seen.append(list(argv))
            if argv[:2] == ["winget", "export"]:
                Path(argv[argv.index("-o") + 1]).write_text(json.dumps(WINGET_EXPORT), encoding="utf-8")
                return ""
            if argv[:2] == ["scoop", "export"]:
                return json.dumps(SCOOP_EXPORT)
            return ""

        result = discover_installed(
            runner=runner,
            which=lambda name: "x" if name in ("winget", "scoop") else None,
            platform="win32",
        )
        ecosystems = {item["ecosystem"] for item in result["records"]}
        self.assertIn("winget", ecosystems)
        self.assertIn("scoop", ecosystems)
        winget_argv = next(argv for argv in seen if argv[:2] == ["winget", "export"])
        self.assertIn("-o", winget_argv)
        self.assertIn("--include-versions", winget_argv)
        self.assertIn(["scoop", "export"], seen)

    def test_windows_discovery_reports_missing_and_failed_managers(self) -> None:
        missing = discover_installed(runner=lambda argv, **kwargs: "", which=lambda name: None, platform="win32")
        self.assertTrue(any("winget" in item for item in missing["unsupported"]))
        self.assertTrue(any("scoop" in item for item in missing["unsupported"]))

        def failing_runner(argv: list[str], **kwargs: object) -> str:
            if argv[:2] == ["winget", "export"]:
                raise DiscoveryCommandError(argv, "winget unavailable", 1)
            if argv[:2] == ["scoop", "export"]:
                return json.dumps(SCOOP_EXPORT)
            return ""

        result = discover_installed(
            runner=failing_runner,
            which=lambda name: "x" if name in ("winget", "scoop") else None,
            platform="win32",
        )
        self.assertTrue(any(item["ecosystem"] == "scoop" for item in result["records"]))
        self.assertTrue(any(item["source"] == "winget" for item in result["failures"]))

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
