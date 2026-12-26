from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

from update import records as rec

Runner = Callable[..., str]


class DiscoveryCommandError(RuntimeError):
    def __init__(self, argv: list[str], message: str, returncode: int | None = None) -> None:
        super().__init__(message)
        self.argv = argv
        self.returncode = returncode


_SECRET_ENV_RE = re.compile(r"(TOKEN|SECRET|PASSWORD|PASSWD|API[_-]?KEY|AUTHORIZATION|COOKIE)", re.IGNORECASE)


def scrub_env(env: dict[str, str] | None = None) -> dict[str, str]:
    source = dict(os.environ if env is None else env)
    return {key: value for key, value in source.items() if not _SECRET_ENV_RE.search(key)}


def _windows_batch_argv(argv: list[str]) -> list[str]:
    if sys.platform != "win32" or not argv:
        return list(argv)
    resolved = shutil.which(argv[0])
    if resolved and resolved.lower().endswith((".cmd", ".bat")):
        comspec = os.environ.get("COMSPEC", "cmd.exe")
        return [comspec, "/c", resolved, *list(argv[1:])]
    return list(argv)


def run_argv(argv: list[str], cwd: Path | None = None, timeout: float = 30.0, check: bool = True) -> str:
    if not argv or not all(isinstance(part, str) for part in argv):
        raise DiscoveryCommandError(list(argv), "argv must be a non-empty list of strings")
    try:
        completed = subprocess.run(
            _windows_batch_argv(list(argv)),
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
            env=scrub_env(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DiscoveryCommandError(list(argv), f"command failed to run: {argv[0]}: {exc}") from exc
    if check and completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()[-500:]
        raise DiscoveryCommandError(
            list(argv), f"command exited {completed.returncode}: {argv[0]}: {detail}", completed.returncode
        )
    return completed.stdout or ""


def _component(
    ecosystem: str,
    name: str,
    version: str | None,
    method: str,
    *,
    kind: str = "installed-tool",
    confidence: str = "verified",
    source: dict[str, Any] | None = None,
    extra_evidence: dict[str, Any] | None = None,
    observed_at: str | None = None,
    environment: str | None = None,
) -> dict[str, Any]:
    evidence: dict[str, Any] = {"method": method}
    if extra_evidence:
        evidence.update(extra_evidence)
    return rec.make_inventory(
        ecosystem=ecosystem,
        name=name,
        kind=kind,
        observed_version=version,
        confidence=confidence,
        source=source,
        evidence=evidence,
        observed_at=observed_at,
        environment=environment,
    )


def parse_npm_list_json(text: str, *, source: str = "npm") -> list[dict[str, Any]]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    dependencies = data.get("dependencies", {}) if isinstance(data, dict) else {}
    items: list[dict[str, Any]] = []
    if isinstance(dependencies, dict):
        for name, meta in dependencies.items():
            if isinstance(meta, dict) and meta.get("version"):
                items.append(_component("npm", str(name), str(meta["version"]), source))
    return items


def parse_pnpm_list_json(text: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    entries = data if isinstance(data, list) else [data]
    items: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        for section in ("dependencies", "devDependencies", "optionalDependencies"):
            group = entry.get(section)
            if not isinstance(group, dict):
                continue
            for name, meta in group.items():
                if isinstance(meta, dict) and meta.get("version"):
                    version = str(meta["version"]).lstrip("^~>=< ")
                    items.append(_component("pnpm", str(name), version, "pnpm"))
    return items


def parse_pip_list_json(text: str, ecosystem: str = "pip") -> list[dict[str, Any]]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    items = data if isinstance(data, list) else []
    result: list[dict[str, Any]] = []
    for entry in items:
        if isinstance(entry, dict) and entry.get("name"):
            result.append(
                _component(
                    ecosystem,
                    str(entry["name"]),
                    str(entry.get("version")) if entry.get("version") else None,
                    ecosystem,
                )
            )
    return result


def parse_poetry_show_text(text: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for line in text.splitlines():
        match = re.match(r"^([A-Za-z0-9_.-]+)\s+(\S+)\s*(?:\s{2,}.*)?$", line.strip())
        if match and match.group(1).lower() not in ("name", "version"):
            items.append(_component("pip", match.group(1), match.group(2), "poetry"))
    return items


def parse_cargo_install_list(text: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for line in text.splitlines():
        match = re.match(r"^([A-Za-z0-9_-]+)\s+v?([^\s:]+)\s*:", line)
        if match:
            items.append(_component("cargo", match.group(1), match.group(2), "cargo-install-list"))
    return items


def parse_brew_list(text: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2:
            items.append(_component("brew", parts[0], parts[1], "brew-list"))
        elif len(parts) == 1:
            items.append(_component("brew", parts[0], None, "brew-list", confidence="inferred"))
    return items


def parse_dpkg_list(text: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            items.append(
                _component(
                    "apt",
                    parts[0],
                    parts[1],
                    "dpkg-query",
                    extra_evidence={"architecture": parts[2] if len(parts) > 2 else None},
                )
            )
    return items


def parse_go_version_m(text: str, binary_name: str) -> dict[str, Any] | None:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("mod\t") or stripped.startswith("mod "):
            parts = stripped.split()
            if len(parts) >= 3:
                module_path = parts[1]
                version = parts[2]
                if version.startswith("v"):
                    return _component(
                        "go", module_path, version, "go-version-m", extra_evidence={"binary": binary_name}
                    )
            return None
    return None


def parse_docker_ps_jsonlines(text: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict):
            continue
        name = str(data.get("Names") or data.get("name") or data.get("ID") or "container").lstrip("/")
        image = str(data.get("Image") or "")
        version = image.rsplit(":", 1)[-1] if ":" in image else None
        items.append(
            _component(
                "docker",
                name,
                version,
                "docker-ps",
                kind="container",
                confidence="verified" if image else "inferred",
                extra_evidence={"image": image or None},
            )
        )
    return items


def parse_yarn_global_dir(root: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    node_modules = root / "node_modules"
    if not node_modules.is_dir():
        return items
    candidates: list[Path] = []
    for child in sorted(node_modules.iterdir()):
        if child.name.startswith("@") and child.is_dir():
            candidates.extend(sorted(child.iterdir()))
        elif child.is_dir():
            candidates.append(child)
    for package_dir in candidates:
        manifest = package_dir / "package.json"
        if not manifest.is_file():
            continue
        try:
            data = json.loads(manifest.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and data.get("name"):
            items.append(
                _component(
                    "npm",
                    str(data["name"]),
                    str(data.get("version")) if data.get("version") else None,
                    "yarn-global-dir",
                )
            )
    return items


def parse_winget_export_json(text: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(text.lstrip("\ufeff"))
    except json.JSONDecodeError:
        return []
    if not isinstance(data, dict):
        return []
    by_id: dict[str, dict[str, Any]] = {}
    raw_sources = data.get("Sources")
    sources = raw_sources if isinstance(raw_sources, list) else []
    for source in sources:
        if not isinstance(source, dict):
            continue
        raw_details = source.get("SourceDetails")
        details = raw_details if isinstance(raw_details, dict) else {}
        source_name = str(details.get("Name") or "")
        raw_packages = source.get("Packages")
        packages = raw_packages if isinstance(raw_packages, list) else []
        for package in packages:
            if not isinstance(package, dict):
                continue
            package_id = str(package.get("PackageIdentifier") or "").strip()
            if not package_id:
                continue
            raw_version = package.get("Version")
            version = str(raw_version).strip() if raw_version is not None else None
            if not version or version.lower() == "unknown":
                version = None
            source_ref = {"kind": "winget-pkgs", "id": package_id} if source_name.lower() == "winget" else None
            record = _component(
                "winget",
                package_id,
                version,
                "winget-export",
                confidence="verified" if version else "unknown",
                source=source_ref,
                extra_evidence={
                    "package_identifier": package_id,
                    "winget_source": source_name,
                    "winget_source_type": str(details.get("Type") or ""),
                },
            )
            existing = by_id.get(str(record["id"]))
            raw_existing_evidence = existing.get("evidence") if existing else None
            existing_evidence = raw_existing_evidence if isinstance(raw_existing_evidence, dict) else {}
            prefer_winget_source = (
                source_name.lower() == "winget"
                and str(existing_evidence.get("winget_source") or "").lower() != "winget"
            )
            if (
                existing is None
                or (existing.get("observed_version") is None and version is not None)
                or prefer_winget_source
            ):
                by_id[str(record["id"])] = record
    return list(by_id.values())


def parse_scoop_export_json(text: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(text.lstrip("\ufeff"))
    except json.JSONDecodeError:
        return []
    if not isinstance(data, dict):
        return []
    bucket_urls: dict[str, str] = {}
    raw_buckets = data.get("buckets")
    buckets = raw_buckets if isinstance(raw_buckets, list) else []
    for bucket in buckets:
        if isinstance(bucket, dict) and bucket.get("Name") and bucket.get("Source"):
            bucket_urls[str(bucket["Name"])] = str(bucket["Source"])
    items: list[dict[str, Any]] = []
    raw_apps = data.get("apps")
    apps = raw_apps if isinstance(raw_apps, list) else []
    for app in apps:
        if not isinstance(app, dict):
            continue
        name = str(app.get("Name") or "").strip()
        if not name:
            continue
        raw_version = app.get("Version")
        version = str(raw_version).strip() if raw_version else None
        bucket = str(app.get("Source") or "")
        bucket_url = bucket_urls.get(bucket, "")
        source_ref = {"kind": "scoop-bucket", "id": bucket_url or bucket} if bucket else None
        info = app.get("Info") or ""
        info_text = " ".join(str(part) for part in info) if isinstance(info, list) else str(info)
        is_global = "global install" in info_text.lower()
        items.append(
            _component(
                "scoop",
                name,
                version,
                "scoop-export",
                confidence="verified" if version else "unknown",
                source=source_ref,
                extra_evidence={"bucket": bucket, "bucket_source": bucket_url, "global": is_global},
            )
        )
    return items


def discover_winget(*, runner: Runner = run_argv) -> list[dict[str, Any]]:
    handle, temp_name = tempfile.mkstemp(prefix="update-winget-export-", suffix=".json")
    os.close(handle)
    target = Path(temp_name)
    argv = ["winget", "export", "-o", str(target), "--include-versions", "--accept-source-agreements"]
    try:
        runner(argv)
        text = target.read_text(encoding="utf-8-sig", errors="replace")
        if not text.strip():
            raise DiscoveryCommandError(argv, "winget export produced empty output")
        try:
            parsed = json.loads(text.lstrip("\ufeff"))
        except json.JSONDecodeError as exc:
            raise DiscoveryCommandError(argv, "winget export produced malformed JSON") from exc
        if not isinstance(parsed, dict):
            raise DiscoveryCommandError(argv, "winget export produced unexpected JSON")
    except DiscoveryCommandError:
        raise
    except OSError as exc:
        raise DiscoveryCommandError(argv, f"winget export output unreadable: {exc}") from exc
    finally:
        with suppress(OSError):
            target.unlink()
    return parse_winget_export_json(text)


def discover_scoop(*, runner: Runner = run_argv) -> list[dict[str, Any]]:
    argv = ["scoop", "export"]
    text = runner(argv)
    if not text.strip():
        raise DiscoveryCommandError(argv, "scoop export produced empty output")
    try:
        parsed = json.loads(text.lstrip("\ufeff"))
    except json.JSONDecodeError as exc:
        raise DiscoveryCommandError(argv, "scoop export produced malformed JSON") from exc
    if not isinstance(parsed, dict):
        raise DiscoveryCommandError(argv, "scoop export produced unexpected JSON")
    return parse_scoop_export_json(text)


def discover_installed(
    *,
    runner: Runner = run_argv,
    which: Callable[[str], str | None] = shutil.which,
    platform: str | None = None,
    observed_at: str | None = None,
) -> dict[str, Any]:
    system = (platform or sys.platform).lower()
    records: list[dict[str, Any]] = []
    unsupported: list[str] = []
    failures: list[dict[str, Any]] = []

    def attempt(label: str, producer: Callable[[], list[dict[str, Any]]]) -> None:
        try:
            found = producer()
        except DiscoveryCommandError as exc:
            failures.append({"source": label, "error": str(exc)[:300]})
            return
        except Exception as exc:
            failures.append({"source": label, "error": str(exc)[:300]})
            return
        records.extend(found)

    if which("npm"):
        attempt("npm", lambda: parse_npm_list_json(runner(["npm", "list", "-g", "--depth=0", "--json"], check=False)))
    else:
        unsupported.append("npm: executable not found")
    if which("pnpm"):
        attempt(
            "pnpm", lambda: parse_pnpm_list_json(runner(["pnpm", "list", "-g", "--depth=0", "--json"], check=False))
        )
    else:
        unsupported.append("pnpm: executable not found")
    if which("yarn"):

        def yarn_items() -> list[dict[str, Any]]:
            directory = runner(["yarn", "global", "dir"]).strip().splitlines()
            if not directory:
                return []
            return parse_yarn_global_dir(Path(directory[-1].strip()))

        attempt("yarn", yarn_items)
    else:
        unsupported.append("yarn: executable not found")
    if which("pip"):
        attempt("pip", lambda: parse_pip_list_json(runner(["pip", "list", "--format=json"])))
    else:
        unsupported.append("pip: executable not found")
    if which("uv"):
        attempt("uv", lambda: parse_pip_list_json(runner(["uv", "pip", "list", "--format=json"]), ecosystem="pip"))
    else:
        unsupported.append("uv: executable not found")
    if which("poetry"):
        unsupported.append("poetry: no machine-global install list; per-project analysis covers Poetry projects")
    if which("cargo"):
        attempt("cargo", lambda: parse_cargo_install_list(runner(["cargo", "install", "--list"])))
    else:
        unsupported.append("cargo: executable not found")
    if which("go"):
        unsupported.append(
            "go: global binaries are discovered per binary with go version -m when a bin directory is supplied"
        )
    if system.startswith("darwin") or system.startswith("linux"):
        if which("brew"):
            attempt("brew", lambda: parse_brew_list(runner(["brew", "list", "--versions"])))
        else:
            unsupported.append("brew: executable not found on this platform")
    if system.startswith("linux"):
        if which("dpkg-query"):
            attempt(
                "dpkg",
                lambda: parse_dpkg_list(runner(["dpkg-query", "-W", "-f=${Package}\t${Version}\t${Architecture}\n"])),
            )
        else:
            unsupported.append("dpkg: executable not found on this platform")
    if system.startswith("win"):
        if which("winget"):
            attempt("winget", lambda: discover_winget(runner=runner))
        else:
            unsupported.append("winget: executable not found")
        if which("scoop"):
            attempt("scoop", lambda: discover_scoop(runner=runner))
        else:
            unsupported.append("scoop: executable not found")
    if which("docker"):
        attempt(
            "docker", lambda: parse_docker_ps_jsonlines(runner(["docker", "ps", "--format", "{{json .}}"], check=False))
        )
    if which("python"):
        try:
            version_text = runner(["python", "--version"]).strip()
            match = re.search(r"(\d+\.\d+\.\d+)", version_text)
            if match:
                records.append(
                    _component(
                        "python",
                        "python",
                        match.group(1),
                        "python-version",
                        kind="environment",
                        extra_evidence={"raw": version_text},
                    )
                )
        except DiscoveryCommandError as exc:
            failures.append({"source": "python-environment", "error": str(exc)[:300]})
    if which("node"):
        try:
            version_text = runner(["node", "--version"]).strip().lstrip("v")
            if version_text:
                records.append(_component("node", "node", version_text, "node-version", kind="environment"))
        except DiscoveryCommandError as exc:
            failures.append({"source": "node-environment", "error": str(exc)[:300]})
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for item in records:
        if item["id"] in seen:
            continue
        seen.add(str(item["id"]))
        unique.append(item)
    return {"records": unique, "unsupported": unsupported, "failures": failures}


def _find_git_roots(roots: list[Path], max_depth: int) -> list[Path]:
    found: list[Path] = []
    skip = {"node_modules", ".venv", ".git", "__pycache__", "target", ".tox"}
    for root in roots:
        if not root.is_dir():
            continue
        stack: list[tuple[Path, int]] = [(root, 0)]
        while stack:
            current, depth = stack.pop()
            if (current / ".git").exists():
                found.append(current)
                continue
            if depth >= max_depth:
                continue
            try:
                children = sorted(current.iterdir(), reverse=True)
            except OSError:
                continue
            for child in children:
                if child.is_dir() and child.name not in skip and not child.name.startswith("."):
                    stack.append((child, depth + 1))
    return sorted(set(found))


def discover_repositories(
    roots: list[Path],
    *,
    runner: Runner = run_argv,
    max_depth: int = 4,
    observed_at: str | None = None,
) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for repo in _find_git_roots(roots, max_depth):
        remote = None
        commit = None
        branch = None
        dirty = None
        try:
            remote = runner(["git", "-C", str(repo), "remote", "get-url", "origin"]).strip() or None
        except DiscoveryCommandError:
            remote = None
        try:
            commit = runner(["git", "-C", str(repo), "rev-parse", "HEAD"]).strip()[:12] or None
        except DiscoveryCommandError as exc:
            failures.append({"source": str(repo.name), "error": str(exc)[:200]})
        try:
            branch = runner(["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"]).strip() or None
        except DiscoveryCommandError:
            branch = None
        try:
            dirty = bool(runner(["git", "-C", str(repo), "status", "--porcelain"]).strip())
        except DiscoveryCommandError:
            dirty = None
        name = remote or repo.name
        source = (
            {"kind": "github", "id": rec.normalize_source_id("github", remote)}
            if remote and "github.com" in remote.lower()
            else None
        )
        if remote and not source:
            source = {"kind": "git-url", "id": rec.strip_url_credentials(remote)}
        records.append(
            _component(
                "git",
                name,
                commit,
                "git-repository-scan",
                kind="repository",
                confidence="verified" if commit else "inferred",
                source=source,
                extra_evidence={
                    "path_name": repo.name,
                    "branch": branch,
                    "dirty": dirty,
                    "remote": rec.strip_url_credentials(remote) if remote else None,
                },
                observed_at=observed_at,
            )
        )
    return {"records": records, "unsupported": [], "failures": failures}


def register_component(
    *,
    ecosystem: str,
    name: str,
    version: str | None = None,
    kind: str = "explicit",
    confidence: str = "inferred",
    source_kind: str | None = None,
    source_id: str | None = None,
    observed_at: str | None = None,
) -> dict[str, Any]:
    source = None
    if source_kind and source_id:
        source = {"kind": source_kind.lower(), "id": rec.normalize_source_id(source_kind, source_id)}
    return _component(
        ecosystem,
        name,
        version,
        "explicit-registration",
        kind=kind,
        confidence=confidence,
        source=source,
        observed_at=observed_at,
    )
