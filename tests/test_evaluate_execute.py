import json
import tempfile
import unittest
from pathlib import Path

from update import records as rec
from update.discovery import DiscoveryCommandError
from update.evaluate import evaluate_all, evaluate_component
from update.execute import Executor
from update.store import Store


def component(version: str = "1.2.3") -> dict:
    return rec.make_inventory(ecosystem="npm", name="demo", observed_version=version)


def release(version: str, *, yanked: bool = False, prerelease: bool = False) -> dict:
    return rec.make_release(
        component_id="npm:demo",
        source_kind="npm-registry",
        source_id="demo",
        version_original=version,
        channel="prerelease" if prerelease else "stable",
        is_prerelease=prerelease,
        yanked=yanked,
    )


class EvaluateTests(unittest.TestCase):
    def test_patch_minor_major_and_uptodate(self) -> None:
        comp = component()
        patch = evaluate_component(comp, [release("1.2.4")])
        self.assertEqual(patch["status"], "recommended")
        self.assertEqual(patch["risk"], "patch")
        major = evaluate_component(comp, [release("2.0.0")])
        self.assertEqual(major["status"], "blocked")
        self.assertTrue(major["requires_major_approval"])
        current = evaluate_component(comp, [release("1.2.3")])
        self.assertEqual(current["status"], "up-to-date")
        yanked = evaluate_component(comp, [release("1.3.0", yanked=True), release("1.2.3")])
        self.assertTrue(any("yanked" in item for item in yanked["uncertainty"]))

    def test_pin_and_declared_range_block(self) -> None:
        comp = component()
        pinned = evaluate_component(comp, [release("1.2.4")], pinned=True)
        self.assertEqual(pinned["status"], "blocked")
        ranged = evaluate_component(comp, [release("2.0.0")], declared_range="^1.0.0", allow_major=True)
        self.assertEqual(ranged["status"], "blocked")
        self.assertTrue(any("does not satisfy" in item for item in ranged["blocked_reasons"]))
        in_range = evaluate_component(comp, [release("1.2.4")], declared_range="^1.0.0", direct=True)
        self.assertEqual(in_range["status"], "recommended")

    def test_transitive_dependency_blocked_from_stored_evidence(self) -> None:
        dep = rec.make_inventory(
            ecosystem="npm",
            name="demo",
            kind="dependency",
            observed_version="1.2.3",
            evidence={"method": "dependency-analysis", "direct": False, "declared_range": "^1.0.0"},
        )
        findings = evaluate_all({"npm:demo": dep}, {"npm:demo": [release("1.2.4")]})
        self.assertEqual(findings[0]["status"], "blocked")
        self.assertTrue(any("transitive" in item for item in findings[0]["blocked_reasons"]))

    def test_prerelease_not_recommended_for_stable_component(self) -> None:
        finding = evaluate_component(component(), [release("2.0.0-rc.1", prerelease=True)])
        self.assertNotEqual(finding["status"], "recommended")


class ExecuteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "ws")
        self.store.ensure_init()
        self.store.upsert_inventory([component()])
        self.store.add_releases([release("1.2.4"), release("2.0.0")])

    def tearDown(self) -> None:
        self.temp.cleanup()

    def fake_runner(self, commands: list[list[str]], *, fail_apply: bool = False) -> object:
        def runner(argv: list[str], **kwargs: object) -> str:
            commands.append(list(argv))
            if fail_apply and argv[:2] == ["npm", "install"]:
                raise DiscoveryCommandError(list(argv), "simulated install failure", 1)
            return ""

        return runner

    def test_no_approval_denied_and_recorded(self) -> None:
        commands: list[list[str]] = []
        executor = Executor(self.store, runner=self.fake_runner(commands), verifier=lambda c, t, p: t)
        result = executor.apply("npm:demo", "1.2.4", approval=None, dry_run=False)
        self.assertEqual(result["status"], "denied")
        self.assertEqual(self.store.load_inventory()["npm:demo"]["observed_version"], "1.2.3")
        self.assertEqual(self.store.load_maintenance()[-1]["outcome"], "denied")
        self.assertEqual(commands, [])

    def test_dry_run_default_changes_nothing(self) -> None:
        executor = Executor(self.store, runner=self.fake_runner([]), verifier=lambda c, t, p: t)
        result = executor.apply("npm:demo", "1.2.4", approval={"explicit": True}, dry_run=True)
        self.assertEqual(result["status"], "planned")
        self.assertEqual(self.store.load_inventory()["npm:demo"]["observed_version"], "1.2.3")

    def test_major_requires_explicit_major_approval(self) -> None:
        executor = Executor(self.store, runner=self.fake_runner([]), verifier=lambda c, t, p: t)
        denied = executor.apply("npm:demo", "2.0.0", approval={"explicit": True}, approved_major=False, dry_run=False)
        self.assertEqual(denied["status"], "denied")
        allowed_commands: list[list[str]] = []
        allowed = Executor(self.store, runner=self.fake_runner(allowed_commands), verifier=lambda c, t, p: t)
        result = allowed.apply("npm:demo", "2.0.0", approval={"explicit": True}, approved_major=True, dry_run=False)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(self.store.load_inventory()["npm:demo"]["observed_version"], "2.0.0")

    def test_failed_apply_keeps_inventory_and_records_failure(self) -> None:
        executor = Executor(self.store, runner=self.fake_runner([], fail_apply=True), verifier=lambda c, t, p: t)
        result = executor.apply("npm:demo", "1.2.4", approval={"explicit": True}, dry_run=False)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.store.load_inventory()["npm:demo"]["observed_version"], "1.2.3")
        outcomes = [item["outcome"] for item in self.store.load_maintenance()]
        self.assertIn("failed", outcomes)

    def test_dirty_worktree_blocks_project_update(self) -> None:
        project = Path(self.temp.name) / "project"
        project.mkdir()

        def runner(argv: list[str], **kwargs: object) -> str:
            if "status" in argv:
                return " M file.txt\n"
            return ""

        executor = Executor(self.store, runner=runner, verifier=lambda c, t, p: t)
        result = executor.apply("npm:demo", "1.2.4", approval={"explicit": True}, dry_run=False, project_root=project)
        self.assertEqual(result["status"], "denied")
        self.assertIn("dirty", result["reason"])

    def test_failed_tests_after_apply_is_partial_and_inventory_not_advanced(self) -> None:
        def runner(argv: list[str], **kwargs: object) -> str:
            if argv and argv[0] == "run-tests":
                raise DiscoveryCommandError(list(argv), "tests failed", 1)
            return ""

        executor = Executor(self.store, runner=runner, verifier=lambda c, t, p: t)
        result = executor.apply(
            "npm:demo", "1.2.4", approval={"explicit": True}, dry_run=False, test_command=["run-tests"]
        )
        self.assertEqual(result["status"], "partial")
        self.assertEqual(self.store.load_inventory()["npm:demo"]["observed_version"], "1.2.3")
        self.assertEqual(self.store.load_maintenance()[-1]["outcome"], "partial")

    def test_pinned_transitive_and_out_of_range_denied_at_execute(self) -> None:
        specs = [
            ("pinned", "1.2.3", True, "1.2.4", "pinned"),
            ("trans", "^1.0.0", False, "1.2.4", "transitive"),
            ("ranged", "^1.0.0", True, "2.0.0", "does not satisfy"),
        ]
        for name, declared, direct, target, expected in specs:
            dep = rec.make_inventory(
                ecosystem="npm",
                name=name,
                kind="dependency",
                observed_version="1.2.3",
                evidence={"method": "dependency-analysis", "direct": direct, "declared_range": declared},
            )
            self.store.upsert_inventory([dep])
            self.store.add_releases(
                [
                    rec.make_release(
                        component_id=f"npm:{name}",
                        source_kind="npm-registry",
                        source_id=name,
                        version_original=target,
                        channel="stable",
                    )
                ]
            )
            commands: list[list[str]] = []
            executor = Executor(self.store, runner=self.fake_runner(commands), verifier=lambda c, t, p: t)
            result = executor.apply(
                f"npm:{name}",
                target,
                approval={"explicit": True},
                approved_major=True,
                dry_run=False,
            )
            self.assertEqual(result["status"], "denied", name)
            self.assertIn(expected, result["reason"])
            self.assertEqual(commands, [])
            self.assertEqual(self.store.load_inventory()[f"npm:{name}"]["observed_version"], "1.2.3")

    def test_winget_and_scoop_plan_commands_are_version_specific(self) -> None:
        executor = Executor(self.store, runner=self.fake_runner([]), verifier=lambda c, t, p: t)
        winget = rec.make_inventory(ecosystem="winget", name="Microsoft.VisualStudioCode", observed_version="1.100.0")
        self.assertEqual(
            executor.plan(winget, "1.101.0")["command"],
            [
                "winget",
                "upgrade",
                "--id",
                "Microsoft.VisualStudioCode",
                "--exact",
                "--source",
                "winget",
                "--version",
                "1.101.0",
                "--accept-package-agreements",
                "--accept-source-agreements",
                "--disable-interactivity",
            ],
        )
        scoop = rec.make_inventory(
            ecosystem="scoop",
            name="git",
            observed_version="2.44.0",
            evidence={"method": "scoop-export", "bucket": "main"},
        )
        self.assertEqual(executor.plan(scoop, "2.45.0")["command"], ["scoop", "install", "main/git@2.45.0"])
        global_scoop = rec.make_inventory(
            ecosystem="scoop",
            name="git",
            observed_version="2.44.0",
            evidence={"method": "scoop-export", "bucket": "main", "global": True},
        )
        self.assertEqual(
            executor.plan(global_scoop, "2.45.0")["command"],
            ["scoop", "install", "--global", "main/git@2.45.0"],
        )

    def test_winget_update_verified_by_reexport_and_mismatch_is_partial(self) -> None:
        winget = rec.make_inventory(ecosystem="winget", name="Microsoft.VisualStudioCode", observed_version="1.100.0")
        other = rec.make_inventory(ecosystem="winget", name="Other.App", observed_version="1.0.0")
        self.store.upsert_inventory([winget, other])
        commands: list[list[str]] = []
        install_kwargs: list[dict[str, object]] = []

        def runner(argv: list[str], **kwargs: object) -> str:
            commands.append(list(argv))
            if argv[:2] == ["winget", "upgrade"]:
                install_kwargs.append(dict(kwargs))
            if argv[:2] == ["winget", "export"]:
                packages = [
                    {"PackageIdentifier": "Microsoft.VisualStudioCode", "Version": "1.101.0"},
                    {"PackageIdentifier": "Other.App", "Version": "1.0.0"},
                ]
                payload = {"Sources": [{"SourceDetails": {"Name": "winget"}, "Packages": packages}]}
                Path(argv[argv.index("-o") + 1]).write_text(json.dumps(payload), encoding="utf-8")
            return ""

        executor = Executor(self.store, runner=runner)
        denied = executor.apply(str(winget["id"]), "1.101.0", approval=None, dry_run=False)
        self.assertEqual(denied["status"], "denied")
        self.assertEqual(commands, [])
        result = executor.apply(str(winget["id"]), "1.101.0", approval={"explicit": True}, dry_run=False)
        self.assertEqual(result["status"], "succeeded", result)
        self.assertEqual(install_kwargs[0].get("timeout"), 600.0)
        self.assertEqual(self.store.load_inventory()[str(winget["id"])]["observed_version"], "1.101.0")
        partial = executor.apply(str(other["id"]), "1.1.0", approval={"explicit": True}, dry_run=False)
        self.assertEqual(partial["status"], "partial")
        self.assertEqual(self.store.load_inventory()[str(other["id"])]["observed_version"], "1.0.0")

    def test_scoop_update_verified_by_export(self) -> None:
        scoop = rec.make_inventory(
            ecosystem="scoop",
            name="git",
            observed_version="2.44.0",
            evidence={
                "method": "scoop-export",
                "bucket": "main",
                "bucket_source": "https://github.com/ScoopInstaller/Main.git",
            },
        )
        self.store.upsert_inventory([scoop])
        commands: list[list[str]] = []

        def runner(argv: list[str], **kwargs: object) -> str:
            commands.append(list(argv))
            if argv[:2] == ["scoop", "export"]:
                return json.dumps(
                    {
                        "buckets": [{"Name": "main", "Source": "https://github.com/ScoopInstaller/Main.git"}],
                        "apps": [{"Name": "git", "Version": "2.45.0", "Source": "main"}],
                    }
                )
            return ""

        executor = Executor(self.store, runner=runner)
        result = executor.apply("scoop:git", "2.45.0", approval={"explicit": True}, dry_run=False)
        self.assertEqual(result["status"], "succeeded", result)
        self.assertIn(["scoop", "install", "main/git@2.45.0"], commands)
        self.assertEqual(self.store.load_inventory()["scoop:git"]["observed_version"], "2.45.0")

    def test_windows_source_eligibility_binding_and_unsafe_version_denied(self) -> None:
        commands: list[list[str]] = []
        executor = Executor(self.store, runner=self.fake_runner(commands), verifier=lambda c, t, p: t)

        msstore = rec.make_inventory(
            ecosystem="winget",
            name="Example.App",
            observed_version="1.0.0",
            evidence={"method": "winget-export", "winget_source": "msstore", "package_identifier": "Example.App"},
        )
        self.store.upsert_inventory([msstore])
        denied = executor.apply(str(msstore["id"]), "1.1.0", approval={"explicit": True}, dry_run=False)
        self.assertEqual(denied["status"], "denied")
        self.assertIn("discovery-only", denied["reason"])

        non_github = rec.make_inventory(
            ecosystem="scoop",
            name="gltool",
            observed_version="1.0.0",
            source={"kind": "scoop-bucket", "id": "https://gitlab.com/example/bucket.git"},
            evidence={
                "method": "scoop-export",
                "bucket": "custom",
                "bucket_source": "https://gitlab.com/example/bucket.git",
            },
        )
        self.store.upsert_inventory([non_github])
        denied = executor.apply(str(non_github["id"]), "1.1.0", approval={"explicit": True}, dry_run=False)
        self.assertEqual(denied["status"], "denied")
        self.assertIn("GitHub-hosted", denied["reason"])

        curl = rec.make_inventory(
            ecosystem="scoop",
            name="curl",
            observed_version="0.9.0",
            source={"kind": "scoop-bucket", "id": "https://github.com/ScoopInstaller/Main.git"},
            evidence={
                "method": "scoop-export",
                "bucket": "main",
                "bucket_source": "https://github.com/ScoopInstaller/Main.git",
            },
        )
        self.store.upsert_inventory([curl])
        self.store.add_releases(
            [
                rec.make_release(
                    component_id=str(curl["id"]),
                    source_kind="scoop-bucket",
                    source_id="scoopinstaller/main/bucket/other.json",
                    version_original="1.0.0",
                    channel="stable",
                )
            ]
        )
        denied = executor.apply(str(curl["id"]), "1.0.0", approval={"explicit": True}, dry_run=False)
        self.assertEqual(denied["status"], "denied")
        self.assertIn("does not match", denied["reason"])

        git = rec.make_inventory(
            ecosystem="scoop",
            name="git",
            observed_version="2.44.0",
            source={"kind": "scoop-bucket", "id": "https://github.com/ScoopInstaller/Main.git"},
            evidence={
                "method": "scoop-export",
                "bucket": "main",
                "bucket_source": "https://github.com/ScoopInstaller/Main.git",
            },
        )
        self.store.upsert_inventory([git])
        denied = executor.apply(str(git["id"]), "1.0&calc", approval={"explicit": True}, dry_run=False)
        self.assertEqual(denied["status"], "denied")
        self.assertIn("unsafe", denied["reason"])
        self.assertEqual(commands, [])

    def test_winget_and_scoop_verifiers_require_matching_subject(self) -> None:
        winget = rec.make_inventory(
            ecosystem="winget",
            name="Microsoft.VisualStudioCode",
            observed_version="1.100.0",
            evidence={"method": "winget-export", "winget_source": "winget"},
        )
        scoop = rec.make_inventory(
            ecosystem="scoop",
            name="git",
            observed_version="2.44.0",
            evidence={
                "method": "scoop-export",
                "bucket": "main",
                "bucket_source": "https://github.com/ScoopInstaller/Main.git",
                "global": False,
            },
        )
        self.store.upsert_inventory([winget, scoop])

        def runner(argv: list[str], **kwargs: object) -> str:
            if argv[:2] == ["winget", "export"]:
                payload = {
                    "Sources": [
                        {
                            "SourceDetails": {"Name": "msstore"},
                            "Packages": [{"PackageIdentifier": "Microsoft.VisualStudioCode", "Version": "1.101.0"}],
                        }
                    ]
                }
                Path(argv[argv.index("-o") + 1]).write_text(json.dumps(payload), encoding="utf-8")
            if argv[:2] == ["scoop", "export"]:
                return json.dumps(
                    {
                        "buckets": [],
                        "apps": [{"Name": "git", "Version": "2.45.0", "Source": "extras", "Info": ""}],
                    }
                )
            return ""

        executor = Executor(self.store, runner=runner)
        winget_result = executor.apply(str(winget["id"]), "1.101.0", approval={"explicit": True}, dry_run=False)
        self.assertEqual(winget_result["status"], "partial")
        self.assertEqual(self.store.load_inventory()[str(winget["id"])]["observed_version"], "1.100.0")
        scoop_result = executor.apply(str(scoop["id"]), "2.45.0", approval={"explicit": True}, dry_run=False)
        self.assertEqual(scoop_result["status"], "partial")
        self.assertEqual(self.store.load_inventory()[str(scoop["id"])]["observed_version"], "2.44.0")

    def test_apply_does_not_overwrite_newer_observation(self) -> None:
        def verifier(component: dict, target: str, project: object) -> str:
            newer = dict(component)
            newer["observed_version"] = "9.9.9"
            self.store.upsert_inventory([newer])
            return target

        executor = Executor(self.store, runner=self.fake_runner([]), verifier=verifier)
        result = executor.apply("npm:demo", "1.2.4", approval={"explicit": True}, dry_run=False)
        self.assertEqual(result["status"], "partial")
        self.assertIn("inventory changed", result["reason"])
        self.assertEqual(self.store.load_inventory()["npm:demo"]["observed_version"], "9.9.9")
        self.assertEqual(self.store.load_maintenance()[-1]["outcome"], "partial")

    def test_evaluate_all_groups(self) -> None:
        other = rec.make_inventory(ecosystem="npm", name="other", observed_version="1.0.0")
        self.store.upsert_inventory([other])
        findings = evaluate_all(self.store.load_inventory(), self.store.releases_by_component())
        self.assertEqual(len(findings), 2)


if __name__ == "__main__":
    unittest.main()
