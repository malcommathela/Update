import json
import os
import tempfile
import threading
import unittest
from pathlib import Path

from update import records as rec
from update.store import CorruptionError, Store, WorkspaceError


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "workspace"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_release_does_not_imply_installation_and_dedup(self) -> None:
        store = Store(self.root)
        store.ensure_init()
        release = rec.make_release(
            component_id="npm:demo",
            source_kind="npm-registry",
            source_id="demo",
            version_original="1.2.3",
        )
        self.assertEqual(store.add_releases([release, dict(release)])["added"], 1)
        self.assertEqual(store.load_releases()[list(store.load_releases())[0]]["version_original"], "1.2.3")
        self.assertEqual(store.load_inventory(), {})

    def test_inventory_only_version_changes_on_verified_observation(self) -> None:
        store = Store(self.root)
        store.ensure_init()
        verified = rec.make_inventory(ecosystem="npm", name="demo", observed_version="1.0.0", confidence="verified")
        store.upsert_inventory([verified])
        inferred = rec.make_inventory(ecosystem="npm", name="demo", observed_version="9.9.9", confidence="inferred")
        result = store.upsert_inventory([inferred])
        self.assertEqual(result["version_held"], 1)
        self.assertEqual(store.load_inventory()["npm:demo"]["observed_version"], "1.0.0")
        self.assertEqual(store.load_inventory()["npm:demo"]["confidence"], "verified")

    def test_failed_maintenance_remains_visible_and_append_only(self) -> None:
        store = Store(self.root)
        store.ensure_init()
        event = rec.make_maintenance(
            component_id="npm:demo", action="update", outcome="failed", old_version="1.0.0", target_version="2.0.0"
        )
        store.append_maintenance([event])
        events = store.load_maintenance()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["outcome"], "failed")

    def test_concurrent_maintenance_appends_do_not_lose_records(self) -> None:
        store = Store(self.root)
        store.ensure_init()
        failures: list[BaseException] = []

        def append_many(start: int) -> None:
            try:
                for index in range(start, start + 25):
                    store.append_maintenance(
                        [rec.make_maintenance(component_id="npm:demo", action=f"check-{index}", outcome="succeeded")]
                    )
            except BaseException as exc:
                failures.append(exc)

        threads = [threading.Thread(target=append_many, args=(offset,)) for offset in (0, 100, 200, 300)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(failures, [])
        self.assertEqual(len(store.load_maintenance()), 100)

    def test_corruption_is_preserved_and_reported(self) -> None:
        store = Store(self.root)
        store.ensure_init()
        store.inventory_path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(CorruptionError):
            store.load_inventory()
        preserved = list(store.inventory_path.parent.glob("inventory.json.corrupt-*"))
        self.assertEqual(len(preserved), 1)
        self.assertEqual(preserved[0].read_text(encoding="utf-8"), "{not json")

    def test_workspace_inside_repo_is_refused(self) -> None:
        repo = Path(self.temp.name) / "repo"
        repo.mkdir()
        previous = os.environ.get("UPDATE_ALLOW_INREPO")
        os.environ.pop("UPDATE_ALLOW_INREPO", None)
        try:
            with self.assertRaises(WorkspaceError):
                Store(repo / "local", repo_root=repo)
        finally:
            if previous is None:
                os.environ.pop("UPDATE_ALLOW_INREPO", None)
            else:
                os.environ["UPDATE_ALLOW_INREPO"] = previous

    def test_secrets_and_url_credentials_are_redacted(self) -> None:
        record = rec.make_inventory(
            ecosystem="git",
            name="https://user:password@example.com/Owner/Repo.git",
            kind="repository",
            evidence={"remote": "https://user:password@example.com/Owner/Repo.git", "api_token": "abc"},
        )
        encoded = json.dumps(record)
        self.assertNotIn("password", encoded)
        self.assertNotIn('"abc"', encoded)
        self.assertIn("[redacted]", encoded)

    def test_backup_writes_manifest_hashes(self) -> None:
        store = Store(self.root)
        store.ensure_init()
        store.upsert_inventory([rec.make_inventory(ecosystem="npm", name="demo", observed_version="1.0.0")])
        destination = Path(self.temp.name) / "backup"
        manifest = store.backup(destination)
        self.assertIn("inventory.json", manifest["files"])
        self.assertTrue((destination / "manifest.json").exists())


if __name__ == "__main__":
    unittest.main()
