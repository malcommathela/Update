from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from update import records as rec

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl


class WorkspaceError(RuntimeError):
    pass


class CorruptionError(WorkspaceError):
    pass


class LockHeldError(WorkspaceError):
    pass


def default_workspace() -> Path:
    override = os.environ.get("UPDATE_WORKSPACE")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".update" / "workspace"


def _default_config() -> dict[str, Any]:
    from update.schedule import default_config

    return default_config()


def _default_state() -> dict[str, Any]:
    return {
        "schema_version": rec.SCHEMA_VERSION,
        "windows": {},
        "findings": [],
        "observations": [],
        "last_check": None,
    }


class Store:
    def __init__(self, root: Path | str | None = None, repo_root: Path | None = None) -> None:
        self.root = Path(root).expanduser() if root is not None else default_workspace()
        with suppress(OSError):
            self.root = self.root.resolve()
        self.repo_root = repo_root.resolve() if repo_root else None
        if self.repo_root is not None and os.environ.get("UPDATE_ALLOW_INREPO") != "1":
            try:
                self.root.relative_to(self.repo_root)
            except ValueError:
                pass
            else:
                raise WorkspaceError(
                    "local workspace must be outside the product repository; "
                    "set UPDATE_WORKSPACE to a private directory outside this repository"
                )
        self.inventory_path = self.root / "records" / "inventory.json"
        self.releases_path = self.root / "records" / "releases.json"
        self.maintenance_path = self.root / "records" / "maintenance.jsonl"
        self.state_path = self.root / "state" / "state.json"
        self.config_path = self.root / "state" / "config.json"
        self.catalogs_dir = self.root / "catalogs"
        self.lock_path = self.root / ".lock"

    def ensure_init(self) -> None:
        self.inventory_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.catalogs_dir.mkdir(parents=True, exist_ok=True)
        with self.locked():
            if not self.inventory_path.exists():
                self._atomic_write_json(self.inventory_path, {})
            if not self.releases_path.exists():
                self._atomic_write_json(self.releases_path, {})
            if not self.maintenance_path.exists():
                self.maintenance_path.touch()
            if not self.state_path.exists():
                self._atomic_write_json(self.state_path, _default_state())
            if not self.config_path.exists():
                self._atomic_write_json(self.config_path, _default_config())
        context_path = self.root / "CONTEXT.md"
        if not context_path.exists():
            context_path.write_text(LOCAL_WORKSPACE_CONTEXT, encoding="utf-8")

    @contextmanager
    def locked(self, blocking: bool = True, timeout: float = 30.0) -> Iterator[None]:
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.lock_path, "a+b") as handle:
            deadline = time.monotonic() + timeout
            while True:
                try:
                    if sys.platform == "win32":
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError as exc:
                    if not blocking or time.monotonic() >= deadline:
                        raise LockHeldError(f"workspace is locked by another session: {self.root}") from exc
                    time.sleep(0.05)
            try:
                yield
            finally:
                with suppress(OSError):
                    if sys.platform == "win32":
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _read_json(self, path: Path, default: Any) -> Any:
        if not path.exists():
            return default
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            stamp = rec.now_iso().replace(":", "").replace("-", "")
            corrupt = path.with_name(f"{path.name}.corrupt-{stamp}")
            shutil.copy2(path, corrupt)
            raise CorruptionError(f"corrupt JSON preserved at {corrupt}: {path}") from exc

    def _atomic_write_json(self, path: Path, data: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        fd, temp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            for _ in range(20):
                try:
                    os.replace(temp_name, path)
                    break
                except PermissionError:
                    time.sleep(0.05)
            else:
                os.replace(temp_name, path)
            if sys.platform != "win32":
                dir_fd = os.open(str(path.parent), os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
        except BaseException:
            with suppress(OSError):
                os.unlink(temp_name)
            raise

    def load_inventory(self) -> dict[str, dict[str, Any]]:
        data = self._read_json(self.inventory_path, {})
        if not isinstance(data, dict):
            raise CorruptionError("inventory.json must contain an object keyed by component id")
        return data

    def load_releases(self) -> dict[str, dict[str, Any]]:
        data = self._read_json(self.releases_path, {})
        if not isinstance(data, dict):
            raise CorruptionError("releases.json must contain an object keyed by dedup key")
        return data

    def releases_by_component(self) -> dict[str, list[dict[str, Any]]]:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for release in self.load_releases().values():
            grouped.setdefault(str(release.get("component_id", "")), []).append(release)
        return grouped

    def load_state(self) -> dict[str, Any]:
        data = self._read_json(self.state_path, _default_state())
        if not isinstance(data, dict):
            raise CorruptionError("state.json must contain an object")
        merged = _default_state()
        merged.update(data)
        return merged

    def load_config(self) -> dict[str, Any]:
        data = self._read_json(self.config_path, _default_config())
        if not isinstance(data, dict):
            raise CorruptionError("config.json must contain an object")
        merged = _default_config()
        merged.update(data)
        return merged

    def save_config(self, config: dict[str, Any]) -> None:
        with self.locked():
            self._atomic_write_json(self.config_path, config)

    @contextmanager
    def locked_state(self) -> Iterator[dict[str, Any]]:
        with self.locked():
            state = self.load_state()
            yield state
            self._atomic_write_json(self.state_path, state)

    def upsert_inventory(self, incoming: list[dict[str, Any]], observed_at: str | None = None) -> dict[str, Any]:
        stamp = observed_at or rec.now_iso()
        added = 0
        updated = 0
        version_held = 0
        with self.locked():
            inventory = self.load_inventory()
            for raw in incoming:
                candidate = rec.redact(dict(raw))
                errors = rec.validate_inventory(candidate)
                if errors:
                    raise WorkspaceError(f"invalid inventory record {candidate.get('id')}: {'; '.join(errors)}")
                component_id = str(candidate["id"])
                existing = inventory.get(component_id)
                if existing is None:
                    candidate["first_observed"] = candidate.get("first_observed") or stamp
                    candidate["last_observed"] = stamp
                    candidate["observation_count"] = int(candidate.get("observation_count", 1))
                    inventory[component_id] = candidate
                    added += 1
                    continue
                merged = dict(existing)
                keep_verified_version = (
                    existing.get("confidence") == "verified"
                    and candidate.get("confidence") != "verified"
                    and existing.get("observed_version") != candidate.get("observed_version")
                )
                if keep_verified_version:
                    merged_version = existing.get("observed_version")
                    version_held += 1
                else:
                    merged_version = candidate.get("observed_version", existing.get("observed_version"))
                for key, value in candidate.items():
                    if value is None and key in merged:
                        continue
                    merged[key] = value
                merged["observed_version"] = merged_version
                if keep_verified_version:
                    merged["confidence"] = existing.get("confidence", merged.get("confidence"))
                merged["first_observed"] = existing.get("first_observed") or stamp
                merged["last_observed"] = stamp
                merged["observation_count"] = int(existing.get("observation_count", 0)) + 1
                merged["schema_version"] = rec.SCHEMA_VERSION
                if candidate.get("source"):
                    merged["source"] = candidate["source"]
                inventory[component_id] = merged
                updated += 1
            self._atomic_write_json(self.inventory_path, inventory)
        self.rebuild_catalogs()
        return {"added": added, "updated": updated, "version_held": version_held}

    def add_releases(self, incoming: list[dict[str, Any]]) -> dict[str, int]:
        added = 0
        duplicates = 0
        with self.locked():
            releases = self.load_releases()
            for raw in incoming:
                candidate = rec.redact(dict(raw))
                errors = rec.validate_release(candidate)
                if errors:
                    raise WorkspaceError(f"invalid release record {candidate.get('id')}: {'; '.join(errors)}")
                key = rec.release_dedup_key(
                    str(candidate["source_kind"]),
                    str(candidate["source_id"]),
                    str(candidate["version_original"]),
                    str(candidate["channel"]),
                )
                if key in releases:
                    duplicates += 1
                    continue
                releases[key] = candidate
                added += 1
            if added:
                self._atomic_write_json(self.releases_path, releases)
        if added:
            self.rebuild_catalogs()
        return {"added": added, "duplicates": duplicates}

    def append_maintenance(self, events: list[dict[str, Any]]) -> int:
        if not events:
            return 0
        with self.locked():
            self.maintenance_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.maintenance_path, "a", encoding="utf-8", newline="\n") as handle:
                for raw in events:
                    record = rec.redact(dict(raw))
                    errors = rec.validate_maintenance(record)
                    if errors:
                        raise WorkspaceError(f"invalid maintenance record {record.get('id')}: {'; '.join(errors)}")
                    handle.write(json.dumps(record, sort_keys=True, ensure_ascii=False) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        return len(events)

    def load_maintenance(self, limit: int | None = None) -> list[dict[str, Any]]:
        if not self.maintenance_path.exists():
            return []
        events: list[dict[str, Any]] = []
        for line in self.maintenance_path.read_text(encoding="utf-8-sig").splitlines():
            if not line.strip():
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise CorruptionError(f"corrupt maintenance line in {self.maintenance_path}") from exc
        if limit is not None and limit >= 0:
            return events[-limit:] if limit else []
        return events

    def rebuild_catalogs(self) -> None:
        try:
            with self.locked(blocking=False):
                self.catalogs_dir.mkdir(parents=True, exist_ok=True)
                inventory = self.load_inventory()
                releases = self.load_releases()
                maintenance = self.load_maintenance()
                inventory_lines = [
                    "# Inventory catalog",
                    "",
                    "Generated from records/inventory.json. Do not edit by hand.",
                    "",
                ]
                for component_id in sorted(inventory):
                    item = inventory[component_id]
                    inventory_lines.append(
                        f"- `{component_id}` kind={item.get('kind')} ecosystem={item.get('ecosystem')} "
                        f"version={item.get('observed_version')} confidence={item.get('confidence')} state={item.get('tracking_state')}"
                    )
                inventory_lines.append("")
                (self.catalogs_dir / "inventory.md").write_text("\n".join(inventory_lines), encoding="utf-8")
                release_lines = [
                    "# Release catalog",
                    "",
                    "Generated from records/releases.json. Do not edit by hand.",
                    "",
                ]
                for key in sorted(releases):
                    item = releases[key]
                    release_lines.append(
                        f"- `{item.get('id')}` component={item.get('component_id')} version={item.get('version_original')} "
                        f"channel={item.get('channel')} yanked={item.get('yanked')}"
                    )
                release_lines.append("")
                (self.catalogs_dir / "releases.md").write_text("\n".join(release_lines), encoding="utf-8")
                maintenance_lines = [
                    "# Maintenance catalog",
                    "",
                    "Generated from records/maintenance.jsonl. Do not edit by hand.",
                    "",
                ]
                for item in maintenance[-200:]:
                    maintenance_lines.append(
                        f"- `{item.get('id')}` at={item.get('occurred_at')} component={item.get('component_id')} "
                        f"action={item.get('action')} outcome={item.get('outcome')}"
                    )
                maintenance_lines.append("")
                (self.catalogs_dir / "maintenance.md").write_text("\n".join(maintenance_lines), encoding="utf-8")
        except LockHeldError:
            pass

    def backup(self, destination: Path) -> dict[str, Any]:
        dest = Path(destination).expanduser().resolve()
        if dest == self.root or self.root in dest.parents:
            raise WorkspaceError("backup destination must be outside the live workspace")
        dest.mkdir(parents=True, exist_ok=True)
        manifest: dict[str, Any] = {"schema_version": rec.SCHEMA_VERSION, "created_at": rec.now_iso(), "files": {}}
        with self.locked():
            sources = {
                "inventory.json": self.inventory_path,
                "releases.json": self.releases_path,
                "maintenance.jsonl": self.maintenance_path,
                "state.json": self.state_path,
                "config.json": self.config_path,
            }
            for name, source in sources.items():
                target = dest / name
                if source.exists():
                    data = source.read_bytes()
                    target.write_bytes(data)
                    manifest["files"][name] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
                else:
                    manifest["files"][name] = {"missing": True}
        (dest / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return manifest


LOCAL_WORKSPACE_CONTEXT = """# Local maintenance workspace

One job: hold one developer's canonical maintenance records outside the product repository.

## Inputs
- Working (this run): `records/inventory.json`
- Working (this run): `records/releases.json`
- Working (this run): `records/maintenance.jsonl`

Do NOT load: the whole workspace for a status question; read `catalogs/` first.

## Process
1. Discovery writes inventory only from observed evidence.
2. Release fetching writes release history only; it never implies installation.
3. Every evaluation or update attempt appends one maintenance event.
4. Corrections are new maintenance events; canonical history is never rewritten.

## Outputs
- `records/inventory.json`, `records/releases.json`, `records/maintenance.jsonl` -> this folder

## Check
Run `update doctor` and confirm no `*.corrupt-*` file was produced by the last load.
"""
