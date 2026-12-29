import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from update import records as rec
from update.cli import main, run_check_pipeline
from update.execute import Executor
from update.notify import build_report, render_report
from update.store import Store


def npm_transport(url: str, headers: dict, data: bytes | None) -> tuple[int, dict, bytes]:
    if url.startswith("https://registry.npmjs.org"):
        payload = {
            "versions": {"1.2.3": {}, "1.2.4": {}},
            "time": {"1.2.3": "2026-01-01", "1.2.4": "2026-02-01"},
            "dist-tags": {"latest": "1.2.4"},
        }
        return 200, {}, json.dumps(payload).encode("utf-8")
    if url.startswith("https://api.osv.dev"):
        return 200, {}, b"{}"
    return 404, {}, b"{}"


class EndToEndTests(unittest.TestCase):
    def test_discover_release_evaluate_approve_update_verify_history(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            store = Store(root / "ws")
            store.ensure_init()
            discovered = rec.make_inventory(
                ecosystem="npm",
                name="demo",
                observed_version="1.2.3",
                confidence="verified",
                evidence={"method": "npm-list"},
            )
            store.upsert_inventory([discovered])
            summary = run_check_pipeline(store, transport=npm_transport)
            self.assertEqual(summary["releases_added"], 2)
            self.assertEqual(len(summary["recommended"]), 1)
            self.assertEqual(summary["recommended"][0]["candidate_version"], "1.2.4")
            report_text = render_report(build_report(store), "text")
            self.assertIn("demo", report_text)
            commands: list[list[str]] = []

            def runner(argv: list[str], **kwargs: object) -> str:
                commands.append(list(argv))
                return ""

            executor = Executor(store, runner=runner, verifier=lambda component, target, project: target)
            result = executor.apply("npm:demo", "1.2.4", approval={"explicit": True}, dry_run=False)
            self.assertEqual(result["status"], "succeeded")
            self.assertEqual(commands[-1], ["npm", "install", "-g", "demo@1.2.4"])
            self.assertEqual(store.load_inventory()["npm:demo"]["observed_version"], "1.2.4")
            outcomes = [item["outcome"] for item in store.load_maintenance()]
            self.assertIn("succeeded", outcomes)
            self.assertIn("started", outcomes)

    def test_rate_limited_check_preserves_prior_release_history(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / "ws")
            store.ensure_init()
            store.upsert_inventory([rec.make_inventory(ecosystem="npm", name="demo", observed_version="1.0.0")])
            summary = run_check_pipeline(store, transport=npm_transport)
            self.assertEqual(summary["releases_added"], 2)
            before = store.load_releases()

            def limited(url: str, headers: dict, data: bytes | None) -> tuple[int, dict, bytes]:
                return 429, {"retry-after": "30"}, b"{}"

            second = run_check_pipeline(store, transport=limited)
            self.assertEqual(len(second["failures"]), 1)
            self.assertEqual(second["failures"][0]["kind"], "rate-limited")
            self.assertEqual(store.load_releases(), before)

    def test_offline_check_uses_stored_releases_only(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / "ws")
            store.ensure_init()
            store.upsert_inventory([rec.make_inventory(ecosystem="npm", name="demo", observed_version="1.2.3")])
            run_check_pipeline(store, transport=npm_transport)

            def forbidden(url: str, headers: dict, data: bytes | None) -> tuple[int, dict, bytes]:
                raise AssertionError("network must not be called offline")

            summary = run_check_pipeline(store, transport=forbidden, offline=True)
            self.assertEqual(summary["failures"], [])
            self.assertEqual(len(summary["recommended"]), 1)

    def test_window_outcome_save_preserves_findings_persisted_by_check(self) -> None:
        from update.cli import _save_window_outcome
        from update.notify import pending_findings, persist_findings

        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / "ws")
            store.ensure_init()
            finding = {
                "component_id": "npm:demo",
                "name": "demo",
                "status": "recommended",
                "current_version": "1.0.0",
                "candidate_version": "1.1.0",
                "risk": "minor",
                "advisories": [],
            }
            stale_snapshot = store.load_state()
            with store.locked_state() as state:
                persist_findings(state, [finding])
            _save_window_outcome(
                store,
                stale_snapshot
                | {
                    "windows": {"2026-01-01|09:00": {"status": "completed", "run_id": "r"}},
                    "last_check": {"run_id": "r"},
                },
            )
            self.assertEqual(len(pending_findings(store.load_state())), 1)
            self.assertEqual(store.load_state()["windows"]["2026-01-01|09:00"]["run_id"], "r")

    def test_session_start_first_run_and_due_window_discover_automatically(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            workspace = str(Path(temp) / "ws")
            self.assertEqual(main(["--workspace", workspace, "init"]), 0)
            first = rec.make_inventory(
                ecosystem="npm",
                name="demo",
                observed_version="1.2.3",
                confidence="verified",
                evidence={"method": "npm-list"},
            )
            second = rec.make_inventory(
                ecosystem="npm",
                name="demo2",
                observed_version="2.0.0",
                confidence="verified",
                evidence={"method": "npm-list"},
            )
            calls: list[int] = []

            def fake_discover() -> dict:
                calls.append(1)
                records = [first] if len(calls) == 1 else [first, second]
                return {"records": records, "unsupported": [], "failures": []}

            with mock.patch("update.discovery.discover_installed", fake_discover):
                self.assertEqual(
                    main(
                        [
                            "--workspace",
                            workspace,
                            "session-start",
                            "--harness",
                            "opencode",
                            "--offline",
                        ]
                    ),
                    0,
                )
                self.assertEqual(len(calls), 1)
                store = Store(Path(workspace))
                self.assertIn("npm:demo", store.load_inventory())
                config = store.load_config()
                config["windows"] = ["00:00", "00:01", "00:02"]
                store.save_config(config)
                self.assertEqual(
                    main(
                        [
                            "--workspace",
                            workspace,
                            "session-start",
                            "--harness",
                            "opencode",
                            "--offline",
                        ]
                    ),
                    0,
                )
                self.assertGreaterEqual(len(calls), 2)
                self.assertIn("npm:demo2", store.load_inventory())

    def test_winget_and_scoop_candidates_evaluated_from_authoritative_sources(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / "ws")
            store.ensure_init()
            winget = rec.make_inventory(
                ecosystem="winget",
                name="Example.App",
                observed_version="1.0.0",
                source={"kind": "winget-pkgs", "id": "Example.App"},
                evidence={"method": "winget-export"},
            )
            scoop = rec.make_inventory(
                ecosystem="scoop",
                name="git",
                observed_version="2.44.0",
                source={"kind": "scoop-bucket", "id": "https://github.com/ScoopInstaller/Main.git"},
                evidence={"method": "scoop-export", "bucket": "main"},
            )
            store.upsert_inventory([winget, scoop])

            def transport(url: str, headers: dict, data: bytes | None) -> tuple[int, dict, bytes]:
                if "winget-pkgs/contents" in url:
                    payload = [{"name": "1.0.0", "type": "dir"}, {"name": "1.1.0", "type": "dir"}]
                    return 200, {}, json.dumps(payload).encode("utf-8")
                if "/contents/bucket/git.json" in url:
                    manifest = json.dumps({"version": "2.45.0"}).encode("utf-8")
                    payload = {"encoding": "base64", "content": base64.b64encode(manifest).decode("ascii")}
                    return 200, {}, json.dumps(payload).encode("utf-8")
                return 404, {}, b"{}"

            summary = run_check_pipeline(store, transport=transport)
            by_id = {item["component_id"]: item for item in summary["findings"]}
            self.assertEqual(by_id[str(winget["id"])]["status"], "recommended")
            self.assertEqual(by_id[str(winget["id"])]["candidate_version"], "1.1.0")
            self.assertEqual(by_id[str(scoop["id"])]["status"], "recommended")
            self.assertEqual(by_id[str(scoop["id"])]["candidate_version"], "2.45.0")

    def test_session_start_records_discovery_failures_in_check_event(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            workspace = str(Path(temp) / "ws")
            self.assertEqual(main(["--workspace", workspace, "init"]), 0)
            demo = rec.make_inventory(
                ecosystem="npm",
                name="demo",
                observed_version="1.2.3",
                confidence="verified",
                evidence={"method": "npm-list"},
            )
            with mock.patch(
                "update.discovery.discover_installed",
                return_value={
                    "records": [demo],
                    "unsupported": [],
                    "failures": [{"source": "winget", "error": "winget export produced malformed JSON"}],
                },
            ):
                self.assertEqual(
                    main(["--workspace", workspace, "session-start", "--harness", "opencode", "--offline"]),
                    0,
                )
            store = Store(Path(workspace))
            check_events = [event for event in store.load_maintenance() if event.get("action") == "check"]
            self.assertEqual(len(check_events), 1)
            self.assertEqual(check_events[0]["outcome"], "partial")
            self.assertEqual(
                check_events[0]["verification"]["discovery_failures"],
                [{"source": "winget", "error": "winget export produced malformed JSON"}],
            )

    def test_report_flags_interrupted_start_until_terminal_event(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / "ws")
            store.ensure_init()
            store.upsert_inventory([rec.make_inventory(ecosystem="npm", name="demo", observed_version="1.2.3")])
            started = rec.make_maintenance(
                component_id="npm:demo",
                action="update",
                outcome="started",
                old_version="1.2.3",
                target_version="1.2.4",
            )
            store.append_maintenance([started])
            report = build_report(store)
            self.assertEqual([event["id"] for event in report["interrupted"]], [started["id"]])
            self.assertIn("no terminal outcome", render_report(report, "text"))
            store.append_maintenance(
                [
                    rec.make_maintenance(
                        component_id="npm:demo",
                        action="update",
                        outcome="succeeded",
                        old_version="1.2.3",
                        target_version="1.2.4",
                    )
                ]
            )
            self.assertEqual(build_report(store)["interrupted"], [])

    def test_session_start_blocks_stored_pinned_dependency_and_update_refuses(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            workspace = str(Path(temp) / "ws")
            self.assertEqual(main(["--workspace", workspace, "init"]), 0)
            store = Store(Path(workspace))
            dep = rec.make_inventory(
                ecosystem="npm",
                name="pinned",
                kind="dependency",
                observed_version="1.2.3",
                evidence={"method": "dependency-analysis", "direct": True, "declared_range": "1.2.3"},
            )
            store.upsert_inventory([dep])
            store.add_releases(
                [
                    rec.make_release(
                        component_id="npm:pinned",
                        source_kind="npm-registry",
                        source_id="pinned",
                        version_original="1.2.4",
                        channel="stable",
                    )
                ]
            )
            with mock.patch(
                "update.discovery.discover_installed",
                return_value={"records": [], "unsupported": [], "failures": []},
            ):
                self.assertEqual(
                    main(
                        [
                            "--workspace",
                            workspace,
                            "session-start",
                            "--harness",
                            "opencode",
                            "--offline",
                        ]
                    ),
                    0,
                )
            findings = store.load_state()["findings"]
            pinned_finding = next(item for item in findings if item["component_id"] == "npm:pinned")
            self.assertEqual(pinned_finding["status"], "blocked")
            self.assertTrue(pinned_finding["pinned"])
            self.assertEqual(
                main(["--workspace", workspace, "update", "npm:pinned", "--approve", "--execute"]),
                1,
            )
            self.assertEqual(store.load_inventory()["npm:pinned"]["observed_version"], "1.2.3")

    def test_cli_init_register_report_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            workspace = str(Path(temp) / "ws")
            self.assertEqual(main(["--workspace", workspace, "init"]), 0)
            self.assertEqual(
                main(
                    [
                        "--workspace",
                        workspace,
                        "register",
                        "--ecosystem",
                        "npm",
                        "--name",
                        "demo",
                        "--version",
                        "1.0.0",
                        "--source-kind",
                        "npm-registry",
                        "--source-id",
                        "demo",
                    ]
                ),
                0,
            )
            self.assertEqual(main(["--workspace", workspace, "report"]), 0)
            with mock.patch(
                "update.discovery.discover_installed",
                return_value={"records": [], "unsupported": [], "failures": []},
            ):
                self.assertEqual(
                    main(
                        [
                            "--workspace",
                            workspace,
                            "session-start",
                            "--harness",
                            "gemini",
                            "--format",
                            "gemini",
                            "--offline",
                        ]
                    ),
                    0,
                )
                self.assertEqual(
                    main(
                        [
                            "--workspace",
                            workspace,
                            "observe",
                            "--harness",
                            "claude",
                            "--tool",
                            "Bash",
                            "--payload",
                            "{}",
                        ]
                    ),
                    0,
                )


if __name__ == "__main__":
    unittest.main()
