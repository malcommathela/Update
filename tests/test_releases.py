import base64
import json
import unittest

from update.releases import (
    OfflineError,
    RateLimitedError,
    ReleaseSourceError,
    UnsupportedSourceError,
    crates_package,
    escape_go_module,
    fetch_component_releases,
    github_releases,
    go_module,
    npm_package,
    osv_advisories,
    pypi_package,
    scoop_bucket_app,
    winget_package,
)


def transport_for(routes: dict[str, tuple[int, object]]) -> object:
    def transport(url: str, headers: dict, data: bytes | None) -> tuple[int, dict, bytes]:
        for prefix, (status, payload) in routes.items():
            if url.startswith(prefix):
                body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
                return status, {}, body
        return 404, {}, b"{}"

    return transport


class ReleaseTests(unittest.TestCase):
    def test_github_releases_preserve_tag_and_prerelease(self) -> None:
        payload = [
            {
                "tag_name": "v1.2.3",
                "name": "Release 1.2.3",
                "prerelease": False,
                "published_at": "2026-01-01T00:00:00Z",
                "html_url": "https://github.com/Owner/Repo/releases/tag/v1.2.3",
            },
            {
                "tag_name": "v2.0.0-rc.1",
                "name": "RC",
                "prerelease": True,
                "published_at": "2026-02-01T00:00:00Z",
                "html_url": "https://github.com/Owner/Repo/releases/tag/v2.0.0-rc.1",
            },
            {"tag_name": "v9.9.9", "draft": True},
        ]
        records = github_releases(
            "Owner/Repo",
            "git:url:x",
            transport=transport_for({"https://api.github.com": (200, payload)}),
            sleep=lambda _: None,
        )
        self.assertEqual([item["version_original"] for item in records], ["v1.2.3", "v2.0.0-rc.1"])
        self.assertEqual(records[1]["channel"], "prerelease")
        self.assertEqual(records[0]["source_id"], "owner/repo")

    def test_npm_registry_dist_tags_and_pypi_yanked_are_distinct(self) -> None:
        npm = npm_package(
            "demo",
            "npm:demo",
            transport=transport_for(
                {
                    "https://registry.npmjs.org": (
                        200,
                        {
                            "versions": {"1.0.0": {}, "2.0.0-beta.1": {}},
                            "time": {"1.0.0": "2026-01-01"},
                            "dist-tags": {"latest": "1.0.0", "next": "2.0.0-beta.1"},
                        },
                    )
                }
            ),
            sleep=lambda _: None,
        )
        self.assertEqual(npm[0]["source_kind"], "npm-registry")
        self.assertEqual(npm[1]["channel"], "prerelease")
        pypi = pypi_package(
            "Demo_Pkg",
            "pip:demo-pkg",
            transport=transport_for(
                {"https://pypi.org": (200, {"releases": {"1.0.0": [{"upload_time": "2026-01-01", "yanked": True}]}})}
            ),
            sleep=lambda _: None,
        )
        self.assertTrue(pypi[0]["yanked"])
        self.assertEqual(pypi[0]["source_id"], "demo-pkg")

    def test_crates_and_go_proxy(self) -> None:
        crates = crates_package(
            "demo",
            "cargo:demo",
            transport=transport_for(
                {
                    "https://crates.io": (
                        200,
                        {"versions": [{"num": "1.0.0", "yanked": False, "created_at": "2026-01-01"}]},
                    )
                }
            ),
            sleep=lambda _: None,
        )
        self.assertEqual(crates[0]["version_original"], "1.0.0")
        self.assertEqual(escape_go_module("github.com/Azure/foo"), "github.com/!azure/foo")

        def go_transport(url: str, headers: dict, data: bytes | None) -> tuple[int, dict, bytes]:
            return 200, {}, b"v1.0.0\nv1.1.0-rc.1\n"

        go = go_module("example.com/mod", "go:example.com-mod", transport=go_transport)
        self.assertEqual(len(go), 2)
        self.assertEqual(go[1]["is_prerelease"], True)

    def test_rate_limit_and_offline_do_not_look_like_success(self) -> None:
        def limited(url: str, headers: dict, data: bytes | None) -> tuple[int, dict, bytes]:
            return 429, {"retry-after": "60"}, b"{}"

        with self.assertRaises(RateLimitedError) as caught:
            npm_package("demo", "npm:demo", transport=limited, sleep=lambda _: None)
        self.assertEqual(caught.exception.retry_after, 60)
        with self.assertRaises(OfflineError):
            npm_package("demo", "npm:demo", transport=limited, offline=True, sleep=lambda _: None)

    def test_registry_and_github_sources_are_not_conflated(self) -> None:
        component = {
            "id": "npm:demo",
            "ecosystem": "npm",
            "name": "demo",
            "source": {"kind": "github", "id": "owner/repo"},
        }
        payload = [
            {
                "tag_name": "v3.0.0",
                "prerelease": False,
                "published_at": "2026-01-01",
                "html_url": "https://github.com/owner/repo/releases/tag/v3.0.0",
            }
        ]
        records = fetch_component_releases(
            component, transport=transport_for({"https://api.github.com": (200, payload)}), sleep=lambda _: None
        )
        self.assertEqual(records[0]["source_kind"], "github-release")

    def test_winget_pkgs_contents_versions(self) -> None:
        seen_urls: list[str] = []

        def transport(url: str, headers: dict, data: bytes | None) -> tuple[int, dict, bytes]:
            seen_urls.append(url)
            payload = [
                {"name": ".validation", "type": "dir"},
                {"name": "1.0.0", "type": "dir"},
                {"name": "1.1.0", "type": "dir"},
                {"name": "Insiders", "type": "dir"},
                {"name": "README.md", "type": "file"},
            ]
            return 200, {}, json.dumps(payload).encode("utf-8")

        records = winget_package("Example.App", "winget:example-app", transport=transport, sleep=lambda _: None)
        self.assertEqual([item["version_original"] for item in records], ["1.0.0", "1.1.0"])
        self.assertEqual(records[0]["source_kind"], "winget-pkgs")
        self.assertEqual(records[0]["source_id"], "Example.App")
        self.assertTrue(seen_urls[0].endswith("/manifests/e/Example/App"))
        with self.assertRaises(ReleaseSourceError):
            winget_package("Example.App", "winget:example-app", transport=transport_for({}), sleep=lambda _: None)
        with self.assertRaises(UnsupportedSourceError):
            winget_package("App", "winget:app", transport=transport, sleep=lambda _: None)
        msstore_component = {
            "id": "winget:example-app",
            "ecosystem": "winget",
            "name": "Example.App",
            "evidence": {"winget_source": "msstore"},
        }
        with self.assertRaises(UnsupportedSourceError):
            fetch_component_releases(msstore_component, transport=transport, sleep=lambda _: None)
        winget_evidence_component = {
            "id": "winget:example-app",
            "ecosystem": "winget",
            "name": "Example.App",
            "evidence": {"winget_source": "winget"},
        }
        resolved = fetch_component_releases(winget_evidence_component, transport=transport, sleep=lambda _: None)
        self.assertEqual([item["version_original"] for item in resolved], ["1.0.0", "1.1.0"])

    def test_scoop_bucket_manifest_latest_version(self) -> None:
        seen_urls: list[str] = []

        def transport(url: str, headers: dict, data: bytes | None) -> tuple[int, dict, bytes]:
            seen_urls.append(url)
            manifest = json.dumps({"version": "2.45.0"}).encode("utf-8")
            payload = {"encoding": "base64", "content": base64.b64encode(manifest).decode("ascii")}
            return 200, {}, json.dumps(payload).encode("utf-8")

        records = scoop_bucket_app(
            "https://github.com/ScoopInstaller/Main.git", "git", "scoop:git", transport=transport, sleep=lambda _: None
        )
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["version_original"], "2.45.0")
        self.assertEqual(records[0]["source_kind"], "scoop-bucket")
        self.assertEqual(records[0]["source_id"], "scoopinstaller/main/bucket/git.json")
        other_app = scoop_bucket_app(
            "https://github.com/ScoopInstaller/Main.git",
            "curl",
            "scoop:curl",
            transport=transport,
            sleep=lambda _: None,
        )
        self.assertEqual(other_app[0]["source_id"], "scoopinstaller/main/bucket/curl.json")
        self.assertNotEqual(other_app[0]["id"], records[0]["id"])
        self.assertTrue(seen_urls[0].endswith("/contents/bucket/git.json"))
        with self.assertRaises(UnsupportedSourceError):
            scoop_bucket_app(
                "https://gitlab.com/example/bucket.git", "git", "scoop:git", transport=transport, sleep=lambda _: None
            )

        def malformed_transport(url: str, headers: dict, data: bytes | None) -> tuple[int, dict, bytes]:
            payload = {"encoding": "base64", "content": base64.b64encode(b"{oops").decode("ascii")}
            return 200, {}, json.dumps(payload).encode("utf-8")

        with self.assertRaises(ReleaseSourceError):
            scoop_bucket_app(
                "https://github.com/ScoopInstaller/Main.git",
                "git",
                "scoop:git",
                transport=malformed_transport,
                sleep=lambda _: None,
            )

        winget_component = {
            "id": "winget:example-app",
            "ecosystem": "winget",
            "name": "Example.App",
            "source": {"kind": "winget-pkgs", "id": "Example.App"},
        }

        def dirs_transport(url: str, headers: dict, data: bytes | None) -> tuple[int, dict, bytes]:
            return 200, {}, json.dumps([{"name": "1.1.0", "type": "dir"}]).encode("utf-8")

        dispatched = fetch_component_releases(winget_component, transport=dirs_transport, sleep=lambda _: None)
        self.assertEqual(dispatched[0]["source_kind"], "winget-pkgs")

    def test_osv_advisories_only_from_authoritative_response(self) -> None:
        def osv_transport(url: str, headers: dict, data: bytes | None) -> tuple[int, dict, bytes]:
            payload = json.loads((data or b"{}").decode("utf-8"))
            self.assertEqual(payload["package"]["ecosystem"], "npm")
            return 200, {}, json.dumps({"vulns": [{"id": "GHSA-example"}]}).encode("utf-8")

        ids, error = osv_advisories("npm", "demo", "1.0.0", transport=osv_transport)
        self.assertEqual(ids, ["GHSA-example"])
        self.assertIsNone(error)
        ids, error = osv_advisories("npm", "demo", "1.0.0", transport=lambda url, headers, data: (500, {}, b""))
        self.assertEqual(ids, [])
        self.assertIsNotNone(error)


if __name__ == "__main__":
    unittest.main()
