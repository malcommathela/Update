import json
import tempfile
import unittest
from pathlib import Path

from update.deps import analyze_project


class DepsTests(unittest.TestCase):
    def write(self, root: Path, name: str, content: str) -> None:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def test_npm_manifest_lock_transitive_and_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.write(
                root,
                "package.json",
                json.dumps(
                    {"dependencies": {"demo": "^1.0.0", "peerish": "^2.0.0"}, "devDependencies": {"tool": "3.0.0"}}
                ),
            )
            self.write(
                root,
                "package-lock.json",
                json.dumps(
                    {
                        "packages": {
                            "": {},
                            "node_modules/demo": {"version": "1.2.0"},
                            "node_modules/peerish": {"version": "3.0.0"},
                            "node_modules/trans": {"version": "0.1.0", "dev": True},
                        }
                    }
                ),
            )
            result = analyze_project(root)
            by_name = {node["name"]: node for node in result["nodes"]}
            self.assertEqual(by_name["demo"]["resolved_version"], "1.2.0")
            self.assertTrue(by_name["demo"]["direct"])
            self.assertFalse(by_name["trans"]["direct"])
            self.assertEqual(by_name["trans"]["scope"], "dev")
            self.assertTrue(any(item["name"] == "peerish" for item in result["mismatches"]))

    def test_python_pyproject_uv_lock_and_requirements(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.write(
                root,
                "pyproject.toml",
                '[project]\nname="demo"\ndependencies=["requests>=2.0", "httpx; python_version < \'3.13\'"]\n\n[dependency-groups]\ndev=["pytest>=8"]\n',
            )
            self.write(
                root,
                "uv.lock",
                'version = 1\n\n[[package]]\nname = "demo"\nversion = "0.1.0"\n\n[[package]]\nname = "requests"\nversion = "2.32.0"\n\n[[package]]\nname = "httpx"\nversion = "0.28.0"\n',
            )
            self.write(root, "requirements.txt", "click==8.1.0\n# comment\n-r other.txt\n")
            self.write(root, "other.txt", "tomli>=2.0\n")
            result = analyze_project(root)
            by_name = {node["name"]: node for node in result["nodes"]}
            self.assertEqual(by_name["requests"]["resolved_version"], "2.32.0")
            self.assertEqual(by_name["pytest"]["scope"], "dev")
            self.assertIn("tomli", by_name)
            self.assertTrue(by_name["httpx"]["marker"])

    def test_cargo_and_go(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.write(
                root,
                "Cargo.toml",
                '[package]\nname="demo"\nversion="0.1.0"\n\n[dependencies]\nserde = { version = "1.0", features = ["derive"] }\nlocal = { path = "vendor/local" }\n',
            )
            self.write(
                root,
                "Cargo.lock",
                'version = 3\n\n[[package]]\nname = "demo"\nversion = "0.1.0"\ndependencies = ["serde"]\n\n[[package]]\nname = "serde"\nversion = "1.0.210"\n',
            )
            result = analyze_project(root)
            by_name = {node["name"]: node for node in result["nodes"]}
            self.assertEqual(by_name["serde"]["resolved_version"], "1.0.210")
            self.assertEqual(by_name["local"]["source_kind"], "local")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.write(
                root,
                "go.mod",
                "module example.com/demo\n\ngo 1.22\n\nrequire github.com/pkg/errors v0.9.1\n\nrequire golang.org/x/text v0.14.0 // indirect\n",
            )
            result = analyze_project(root)
            by_name = {node["name"]: node for node in result["nodes"]}
            self.assertTrue(by_name["github.com/pkg/errors"]["direct"])
            self.assertFalse(by_name["golang.org/x/text"]["direct"])

    def test_npm_workspace_and_malformed_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.write(
                root, "package.json", json.dumps({"workspaces": ["packages/*"], "dependencies": {"rootdep": "1.0.0"}})
            )
            self.write(root, "packages/a/package.json", json.dumps({"dependencies": {"adep": "^2.0.0"}}))
            self.write(root, "packages/b/package.json", json.dumps({"dependencies": {"bdep": "^3.0.0"}}))
            result = analyze_project(root)
            names = {node["name"] for node in result["nodes"]}
            self.assertIn("adep", names)
            self.assertIn("bdep", names)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.write(root, "pyproject.toml", "[project\ninvalid")
            result = analyze_project(root)
            self.assertTrue(result["errors"])
            self.assertEqual(result["nodes"], [])

    def test_analysis_never_modifies_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = root / "package.json"
            manifest.write_text(json.dumps({"dependencies": {"demo": "1.0.0"}}), encoding="utf-8")
            before = manifest.read_bytes()
            analyze_project(root)
            self.assertEqual(manifest.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
