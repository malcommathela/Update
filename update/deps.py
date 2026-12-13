from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

from update import records as rec
from update.versions import satisfies

_SCOPE_BY_KEY = {
    "dependencies": "runtime",
    "devDependencies": "dev",
    "optionalDependencies": "optional",
    "peerDependencies": "peer",
}


def _node(
    ecosystem: str,
    name: str,
    *,
    declared_range: str | None = None,
    resolved_version: str | None = None,
    direct: bool = False,
    scope: str = "unknown",
    source_kind: str = "registry",
    alias: str | None = None,
    marker: str | None = None,
    manifest: str | None = None,
) -> dict[str, Any]:
    return {
        "component_id": rec.stable_component_id(ecosystem, rec.normalize_package_name(ecosystem, name)),
        "ecosystem": ecosystem,
        "name": rec.normalize_package_name(ecosystem, name),
        "declared_range": declared_range,
        "resolved_version": resolved_version,
        "direct": bool(direct),
        "scope": scope,
        "source_kind": source_kind,
        "alias": alias,
        "marker": marker,
        "manifest": manifest,
    }


def _npm_range_info(raw: str) -> tuple[str, str | None, str]:
    text = str(raw).strip()
    if text.startswith("npm:"):
        body = text[4:]
        if "@" in body[1:]:
            target, _, version_range = body.rpartition("@")
            return target, version_range or "*", "registry"
        return body, "*", "registry"
    if text.startswith(("git+", "git://", "github:", "http://", "https://")):
        return text, None, "git"
    if text.startswith(("file:", "link:", "workspace:")):
        return text, None, "local"
    return text, text, "registry"


def parse_package_json(path: Path) -> tuple[list[dict[str, Any]], list[Path], list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []
    workspace_members: list[Path] = []
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        return [], [], [{"file": path.name, "error": str(exc)[:200]}]
    if not isinstance(data, dict):
        return [], [], [{"file": path.name, "error": "package.json must be an object"}]
    rel = path.name
    for key, scope in _SCOPE_BY_KEY.items():
        group = data.get(key)
        if not isinstance(group, dict):
            continue
        for name, raw in group.items():
            target, declared, source_kind = _npm_range_info(str(raw))
            alias = target if target != name and source_kind == "registry" else None
            nodes.append(
                _node(
                    "npm",
                    str(name),
                    declared_range=declared,
                    direct=True,
                    scope=scope,
                    source_kind=source_kind,
                    alias=alias,
                    manifest=rel,
                )
            )
    overrides = data.get("overrides")
    if isinstance(overrides, dict):
        for name, raw in overrides.items():
            if str(name).startswith("$"):
                continue
            _target, declared, _kind = (
                _npm_range_info(str(raw)) if not isinstance(raw, dict) else (str(name), None, "registry")
            )
            nodes.append(_node("npm", str(name), declared_range=declared, direct=False, scope="override", manifest=rel))
    workspaces = data.get("workspaces")
    patterns: list[str] = []
    if isinstance(workspaces, list):
        patterns = [str(item) for item in workspaces]
    elif isinstance(workspaces, dict) and isinstance(workspaces.get("packages"), list):
        patterns = [str(item) for item in workspaces["packages"]]
    for pattern in patterns:
        cleaned = pattern[:-3] if pattern.endswith("/**") else pattern
        if "*" in cleaned:
            for hit in sorted(path.parent.glob(cleaned)):
                if hit.is_file() and hit.name == "package.json":
                    workspace_members.append(hit)
                elif hit.is_dir() and (hit / "package.json").is_file():
                    workspace_members.append(hit / "package.json")
            for hit in sorted(path.parent.glob(f"{cleaned}/package.json")):
                if hit.is_file():
                    workspace_members.append(hit)
        else:
            candidate = path.parent / cleaned / "package.json"
            if candidate.is_file():
                workspace_members.append(candidate)
    deduped = sorted(set(workspace_members))
    return nodes, deduped, errors


def parse_package_lock(path: Path) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    resolved: dict[str, dict[str, Any]] = {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        return {}, [{"file": path.name, "error": str(exc)[:200]}]
    packages = data.get("packages") if isinstance(data, dict) else None
    if isinstance(packages, dict):
        for location, meta in packages.items():
            if not location or not isinstance(meta, dict) or not meta.get("version"):
                continue
            if location.startswith("node_modules/") or "/node_modules/" in location:
                name = location.rsplit("node_modules/", 1)[-1]
            else:
                continue
            resolved[name] = {
                "version": str(meta["version"]),
                "dev": bool(meta.get("dev")),
                "resolved": meta.get("resolved"),
            }
        return resolved, errors
    dependencies = data.get("dependencies") if isinstance(data, dict) else None
    if isinstance(dependencies, dict):
        stack: list[tuple[str, dict[str, Any]]] = [
            (name, meta) for name, meta in dependencies.items() if isinstance(meta, dict)
        ]
        while stack:
            name, meta = stack.pop()
            if meta.get("version"):
                resolved[name] = {
                    "version": str(meta["version"]),
                    "dev": bool(meta.get("dev")),
                    "resolved": meta.get("resolved"),
                }
            nested = meta.get("dependencies")
            if isinstance(nested, dict):
                stack.extend((n, m) for n, m in nested.items() if isinstance(m, dict))
    return resolved, errors


def parse_yarn_lock(path: Path) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    resolved: dict[str, dict[str, Any]] = {}
    errors: list[dict[str, Any]] = []
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        return {}, [{"file": path.name, "error": str(exc)[:200]}]
    current_names: list[str] = []
    in_block = False
    for line in text.splitlines():
        if not line.strip():
            continue
        if not line.startswith((" ", "\t")) and line.rstrip().endswith(":"):
            keys = line.rstrip()[:-1]
            current_names = []
            for part in keys.split(","):
                cleaned = part.strip().strip('"')
                if "@" in cleaned:
                    name = (
                        cleaned.rsplit("@", 1)[0]
                        if not cleaned.startswith("@")
                        else "@" + cleaned[1:].rsplit("@", 1)[0]
                    )
                    current_names.append(name)
            in_block = True
        elif in_block:
            match = re.match(r'\s+version\s+"?([^"\s]+)"?', line)
            if match:
                for name in current_names:
                    resolved[name] = {"version": match.group(1), "dev": False, "resolved": None}
    return resolved, errors


def _pep508_range(raw: str) -> dict[str, Any]:
    text = str(raw).strip()
    marker = None
    if ";" in text:
        text, marker_part = text.split(";", 1)
        marker = marker_part.strip() or None
        text = text.strip()
    match = re.match(r"^([A-Za-z0-9_.-]+)(\[[^\]]*\])?\s*(.*)$", text)
    if not match:
        return {"name": text, "range": None, "marker": marker, "source_kind": "registry"}
    name = match.group(1)
    rest = match.group(3).strip()
    if rest.startswith("@"):
        url = rest[1:].strip()
        kind = "git" if url.startswith(("git+", "https://github")) else "registry"
        return {"name": name, "range": None, "marker": marker, "source_kind": kind, "target": url}
    if rest.startswith(("http://", "https://", "git+", "file:")):
        return {
            "name": name,
            "range": None,
            "marker": marker,
            "source_kind": "git" if "git+" in rest else "local",
            "target": rest,
        }
    spec = rest.split("(")[0].split(";")[0].strip() if rest else None
    if rest.startswith("(") and rest.endswith(")"):
        spec = rest[1:-1].strip()
    return {"name": name, "range": spec or None, "marker": marker, "source_kind": "registry"}


def parse_requirements(path: Path, seen: set[Path] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    seen = seen or set()
    resolved_path = path.resolve()
    if resolved_path in seen:
        return [], []
    seen.add(resolved_path)
    nodes: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError as exc:
        return [], [{"file": path.name, "error": str(exc)[:200]}]
    for raw_line in lines:
        line = raw_line.split(" #", 1)[0].strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("-r ") or line.startswith("--requirement "):
            include = line.split(None, 1)[1].strip()
            child = path.parent / include
            if child.is_file():
                child_nodes, child_errors = parse_requirements(child, seen)
                nodes.extend(child_nodes)
                errors.extend(child_errors)
            else:
                errors.append({"file": path.name, "error": f"included requirements not found: {include}"})
            continue
        if line.startswith("-e ") or line.startswith("--editable "):
            target = line.split(None, 1)[1].strip()
            nodes.append(_node("pip", target, direct=True, scope="runtime", source_kind="local", manifest=path.name))
            continue
        if line.startswith("-"):
            errors.append({"file": path.name, "error": f"unsupported requirements option: {line[:80]}"})
            continue
        if line.startswith(("git+", "http://", "https://")):
            nodes.append(_node("pip", line, direct=True, scope="runtime", source_kind="git", manifest=path.name))
            continue
        info = _pep508_range(line)
        nodes.append(
            _node(
                "pip",
                str(info["name"]),
                declared_range=info.get("range"),
                direct=True,
                scope="runtime",
                source_kind=str(info.get("source_kind", "registry")),
                alias=str(info["target"]) if info.get("target") and info.get("source_kind") == "registry" else None,
                marker=info.get("marker"),
                manifest=path.name,
            )
        )
    return nodes, errors


def parse_pyproject(path: Path) -> tuple[list[dict[str, Any]], list[str], list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []
    workspace_members: list[str] = []
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        return [], [], [{"file": path.name, "error": str(exc)[:200]}]
    project = data.get("project", {}) if isinstance(data.get("project"), dict) else {}
    dependencies = project.get("dependencies", []) if isinstance(project, dict) else []
    if isinstance(dependencies, list):
        for raw in dependencies:
            info = _pep508_range(str(raw))
            nodes.append(
                _node(
                    "pip",
                    str(info["name"]),
                    declared_range=info.get("range"),
                    direct=True,
                    scope="runtime",
                    source_kind=str(info.get("source_kind", "registry")),
                    marker=info.get("marker"),
                    manifest=path.name,
                )
            )
    optional = project.get("optional-dependencies", {}) if isinstance(project, dict) else {}
    if isinstance(optional, dict):
        for _group, entries in optional.items():
            if isinstance(entries, list):
                for raw in entries:
                    info = _pep508_range(str(raw))
                    nodes.append(
                        _node(
                            "pip",
                            str(info["name"]),
                            declared_range=info.get("range"),
                            direct=True,
                            scope="optional",
                            source_kind="registry",
                            marker=info.get("marker"),
                            manifest=path.name,
                        )
                    )
    groups = data.get("dependency-groups", {})
    if isinstance(groups, dict):
        for _group, entries in groups.items():
            if isinstance(entries, list):
                for raw in entries:
                    if isinstance(raw, str):
                        info = _pep508_range(raw)
                        nodes.append(
                            _node(
                                "pip",
                                str(info["name"]),
                                declared_range=info.get("range"),
                                direct=True,
                                scope="dev",
                                source_kind="registry",
                                marker=info.get("marker"),
                                manifest=path.name,
                            )
                        )
    tool = data.get("tool", {}) if isinstance(data.get("tool"), dict) else {}
    poetry = tool.get("poetry", {}) if isinstance(tool, dict) else {}
    poetry_deps = poetry.get("dependencies", {}) if isinstance(poetry, dict) else {}
    if isinstance(poetry_deps, dict):
        for name, raw in poetry_deps.items():
            if str(name).lower() == "python":
                continue
            version_range = (
                raw
                if isinstance(raw, str)
                else (str(raw.get("version")) if isinstance(raw, dict) and raw.get("version") else None)
            )
            source_kind = "git" if isinstance(raw, dict) and raw.get("git") else "registry"
            if isinstance(raw, dict) and raw.get("path"):
                source_kind = "local"
            nodes.append(
                _node(
                    "pip",
                    str(name),
                    declared_range=version_range,
                    direct=True,
                    scope="runtime",
                    source_kind=source_kind,
                    manifest=path.name,
                )
            )
        dev_group = poetry.get("group", {})
        if isinstance(dev_group, dict):
            for _group_name, group_data in dev_group.items():
                group_deps = group_data.get("dependencies", {}) if isinstance(group_data, dict) else {}
                if isinstance(group_deps, dict):
                    for name, raw in group_deps.items():
                        version_range = (
                            raw
                            if isinstance(raw, str)
                            else (str(raw.get("version")) if isinstance(raw, dict) and raw.get("version") else None)
                        )
                        nodes.append(
                            _node(
                                "pip",
                                str(name),
                                declared_range=version_range,
                                direct=True,
                                scope="dev",
                                source_kind="registry",
                                manifest=path.name,
                            )
                        )
    uv = tool.get("uv", {}) if isinstance(tool, dict) else {}
    workspace = uv.get("workspace", {}) if isinstance(uv, dict) else {}
    members = workspace.get("members", []) if isinstance(workspace, dict) else []
    if isinstance(members, list):
        workspace_members = [str(item) for item in members]
    hatch = tool.get("hatch", {}) if isinstance(tool, dict) else {}
    build = data.get("build-system", {})
    _ = hatch, build
    deduped: dict[str, dict[str, Any]] = {}
    for node in nodes:
        key = (node["name"], node["scope"], node["declared_range"])
        deduped.setdefault(str(key), node)
    return list(deduped.values()), workspace_members, errors


def parse_toml_lock(path: Path) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], dict[str, list[str]]]:
    errors: list[dict[str, Any]] = []
    resolved: dict[str, dict[str, Any]] = {}
    direct_map: dict[str, list[str]] = {}
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        return {}, [{"file": path.name, "error": str(exc)[:200]}], {}
    packages = data.get("package", []) if path.name == "Cargo.lock" else data.get("package", [])
    if path.name == "uv.lock":
        packages = data.get("package", [])
    if isinstance(packages, list):
        for package in packages:
            if not isinstance(package, dict) or not package.get("name"):
                continue
            name = rec.normalize_package_name("pip" if path.name != "Cargo.lock" else "cargo", str(package["name"]))
            source = str(package.get("source", "registry")) if package.get("source") else "registry"
            direct_map[name] = (
                [
                    str(dep.get("name"))
                    for dep in package.get("dependencies", [])
                    if isinstance(dep, dict) and dep.get("name")
                ]
                if isinstance(package.get("dependencies"), list)
                else []
            )
            resolved[name] = {
                "version": str(package.get("version")) if package.get("version") else None,
                "dev": False,
                "resolved": source,
            }
    return resolved, errors, direct_map


def parse_cargo_toml(path: Path) -> tuple[list[dict[str, Any]], list[str], list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []
    members: list[str] = []
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        return [], [], [{"file": path.name, "error": str(exc)[:200]}]

    def add_section(section: Any, scope: str) -> None:
        if not isinstance(section, dict):
            return
        for name, raw in section.items():
            if isinstance(raw, str):
                nodes.append(
                    _node("cargo", str(name), declared_range=raw, direct=True, scope=scope, manifest=path.name)
                )
            elif isinstance(raw, dict):
                if raw.get("path"):
                    nodes.append(
                        _node("cargo", str(name), direct=True, scope=scope, source_kind="local", manifest=path.name)
                    )
                elif raw.get("git"):
                    nodes.append(
                        _node("cargo", str(name), direct=True, scope=scope, source_kind="git", manifest=path.name)
                    )
                else:
                    nodes.append(
                        _node(
                            "cargo",
                            str(name),
                            declared_range=str(raw.get("version")) if raw.get("version") else None,
                            direct=True,
                            scope="optional" if raw.get("optional") else scope,
                            manifest=path.name,
                        )
                    )

    for key, scope in (("dependencies", "runtime"), ("dev-dependencies", "dev"), ("build-dependencies", "build")):
        add_section(data.get(key), scope)
    target = data.get("target", {})
    if isinstance(target, dict):
        for _triple, section in target.items():
            if isinstance(section, dict):
                for key, scope in (
                    ("dependencies", "runtime"),
                    ("dev-dependencies", "dev"),
                    ("build-dependencies", "build"),
                ):
                    add_section(section.get(key), scope)
    workspace = data.get("workspace", {}) if isinstance(data.get("workspace"), dict) else {}
    workspace_members = workspace.get("members", []) if isinstance(workspace, dict) else []
    if isinstance(workspace_members, list):
        members = [str(item) for item in workspace_members]
    add_section(workspace.get("dependencies", {}) if isinstance(workspace, dict) else {}, "workspace")
    for node in nodes:
        if node["scope"] == "workspace":
            node["direct"] = False
    return nodes, members, errors


def parse_go_mod(path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []
    replacements: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError as exc:
        return [], [], [{"file": path.name, "error": str(exc)[:200]}]
    in_require = False
    in_replace = False
    for raw in lines:
        line = raw.strip()
        if line.startswith("require ("):
            in_require = True
            continue
        if line.startswith("replace ("):
            in_replace = True
            continue
        if line == ")":
            in_require = False
            in_replace = False
            continue
        if line.startswith("require "):
            parts = line.split()
            if len(parts) >= 3:
                nodes.append(
                    _node(
                        "go",
                        parts[1],
                        declared_range=parts[2],
                        resolved_version=parts[2],
                        direct="// indirect" not in line,
                        scope="runtime",
                        manifest=path.name,
                    )
                )
            continue
        if line.startswith("replace "):
            parts = line.split()
            if len(parts) >= 2:
                replacements.append({"from": parts[1], "raw": line})
            continue
        if in_require and line and not line.startswith("//"):
            parts = line.split()
            if len(parts) >= 2:
                indirect = "// indirect" in line
                nodes.append(
                    _node(
                        "go",
                        parts[0],
                        declared_range=parts[1],
                        resolved_version=parts[1],
                        direct=not indirect,
                        scope="runtime",
                        manifest=path.name,
                    )
                )
        if in_replace and line:
            replacements.append({"raw": line})
    for node in nodes:
        for replacement in replacements:
            if replacement.get("from") == node["name"]:
                node["source_kind"] = (
                    "local"
                    if "=>" in str(replacement.get("raw", ""))
                    and (
                        "../" in str(replacement.get("raw", ""))
                        or "/" in str(replacement.get("raw", "").split("=>")[-1].strip().split()[0])
                    )
                    else "git"
                )
                node["declared_range"] = str(replacement.get("raw", ""))[:200]
    return nodes, replacements, errors


def parse_pipfile_lock(path: Path) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        return {}, [{"file": path.name, "error": str(exc)[:200]}]
    resolved: dict[str, dict[str, Any]] = {}
    if isinstance(data, dict):
        for section, scope in (("default", "runtime"), ("develop", "dev")):
            group = data.get(section)
            if isinstance(group, dict):
                for name, meta in group.items():
                    if isinstance(meta, dict):
                        version = str(meta.get("version", "")).lstrip("=")
                        resolved[rec.normalize_package_name("pip", str(name))] = {
                            "version": version or None,
                            "dev": scope == "dev",
                            "resolved": meta.get("index"),
                        }
    return resolved, []


def _merge_declared_resolved(
    declared: list[dict[str, Any]],
    resolved: dict[str, dict[str, Any]],
    ecosystem: str,
) -> list[dict[str, Any]]:
    nodes: dict[str, dict[str, Any]] = {}
    for node in declared:
        normalized = rec.normalize_package_name(ecosystem, str(node["name"]))
        key = f"{normalized}|{node.get('scope', 'unknown')}"
        existing = nodes.get(key)
        entry = resolved.get(normalized)
        if entry:
            node["resolved_version"] = entry.get("version")
        if existing is None:
            nodes[key] = dict(node)
        else:
            if not existing.get("resolved_version") and node.get("resolved_version"):
                existing["resolved_version"] = node["resolved_version"]
    for name, entry in resolved.items():
        normalized = rec.normalize_package_name(ecosystem, name)
        if any(node["name"] == normalized for node in nodes.values()):
            continue
        nodes[f"{normalized}|transitive"] = _node(
            ecosystem,
            normalized,
            resolved_version=entry.get("version"),
            direct=False,
            scope="dev" if entry.get("dev") else "transitive",
            source_kind="registry",
        )
    return list(nodes.values())


def analyze_project(root: Path) -> dict[str, Any]:
    root = Path(root)
    nodes: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []
    unsupported: list[str] = []
    errors: list[dict[str, Any]] = []
    manifests: list[str] = []

    def add_errors(found: list[dict[str, Any]]) -> None:
        errors.extend(found)

    package_root = root / "package.json"
    if package_root.is_file():
        manifests.append("package.json")
        declared, members, errs = parse_package_json(package_root)
        add_errors(errs)
        resolved: dict[str, dict[str, Any]] = {}
        if (root / "package-lock.json").is_file():
            resolved, errs = parse_package_lock(root / "package-lock.json")
            manifests.append("package-lock.json")
            add_errors(errs)
        elif (root / "yarn.lock").is_file():
            resolved, errs = parse_yarn_lock(root / "yarn.lock")
            manifests.append("yarn.lock")
            add_errors(errs)
        else:
            unsupported.append(
                "npm/pnpm: no package-lock.json or yarn.lock found; transitive resolution unavailable (pnpm-lock.yaml parsing is unsupported)"
            )
        nodes.extend(_merge_declared_resolved(declared, resolved, "npm"))
        for member in members:
            manifests.append(str(member.relative_to(root)) if member.is_relative_to(root) else member.name)
            member_declared, _nested, errs = parse_package_json(member)
            add_errors(errs)
            nodes.extend(_merge_declared_resolved(member_declared, resolved, "npm"))

    pyproject = root / "pyproject.toml"
    requirements = root / "requirements.txt"
    if pyproject.is_file():
        manifests.append("pyproject.toml")
        declared, _members, errs = parse_pyproject(pyproject)
        add_errors(errs)
        resolved = {}
        lock_ecosystem = "pip"
        for lock_name in ("uv.lock", "poetry.lock"):
            if (root / lock_name).is_file():
                resolved, errs, _direct = parse_toml_lock(root / lock_name)
                manifests.append(lock_name)
                add_errors(errs)
                lock_ecosystem = "pip"
                break
        nodes.extend(_merge_declared_resolved(declared, resolved, lock_ecosystem))
    if requirements.is_file():
        manifests.append("requirements.txt")
        declared, errs = parse_requirements(requirements)
        add_errors(errs)
        resolved = {}
        if (root / "Pipfile.lock").is_file():
            resolved, errs = parse_pipfile_lock(root / "Pipfile.lock")
            manifests.append("Pipfile.lock")
            add_errors(errs)
        nodes.extend(_merge_declared_resolved(declared, resolved, "pip"))
    if (root / "Pipfile.lock").is_file() and not pyproject.is_file() and not requirements.is_file():
        manifests.append("Pipfile.lock")
        resolved, errs = parse_pipfile_lock(root / "Pipfile.lock")
        add_errors(errs)
        nodes.extend(_merge_declared_resolved([], resolved, "pip"))
    if list(root.glob("requirements*.txt")) and not requirements.is_file() and not pyproject.is_file():
        unsupported.append(
            "requirements files other than requirements.txt are not auto-discovered; pass the project root containing requirements.txt"
        )

    cargo_toml = root / "Cargo.toml"
    if cargo_toml.is_file():
        manifests.append("Cargo.toml")
        declared, cargo_members, errs = parse_cargo_toml(cargo_toml)
        add_errors(errs)
        resolved = {}
        if (root / "Cargo.lock").is_file():
            resolved, errs, _direct = parse_toml_lock(root / "Cargo.lock")
            manifests.append("Cargo.lock")
            add_errors(errs)
        else:
            unsupported.append("cargo: no Cargo.lock found; transitive resolution unavailable")
        nodes.extend(_merge_declared_resolved(declared, resolved, "cargo"))
        for cargo_member in cargo_members:
            member_toml = root / cargo_member / "Cargo.toml"
            if "*" in cargo_member:
                for candidate in sorted(root.glob(cargo_member.replace("/*", "/*/Cargo.toml"))):
                    manifests.append(str(candidate.relative_to(root)))
                    member_declared, _cargo_nested, errs = parse_cargo_toml(candidate)
                    add_errors(errs)
                    nodes.extend(_merge_declared_resolved(member_declared, resolved, "cargo"))
            elif member_toml.is_file():
                manifests.append(str(member_toml.relative_to(root)))
                member_declared, _cargo_nested, errs = parse_cargo_toml(member_toml)
                add_errors(errs)
                nodes.extend(_merge_declared_resolved(member_declared, resolved, "cargo"))

    go_mod = root / "go.mod"
    if go_mod.is_file():
        manifests.append("go.mod")
        declared, _replacements, errs = parse_go_mod(go_mod)
        add_errors(errs)
        resolved = {
            str(node["name"]): {"version": node.get("resolved_version"), "dev": False}
            for node in declared
            if node.get("resolved_version")
        }
        nodes.extend(_merge_declared_resolved(declared, resolved, "go"))
        unsupported.append(
            "go: go.sum hashes are not used as version evidence; go.mod requirements are the resolved set"
        )

    if (root / "pnpm-lock.yaml").is_file() and "package-lock.json" not in manifests and "yarn.lock" not in manifests:
        unsupported.append(
            "pnpm-lock.yaml parsing is unsupported; declared ranges from package.json are still reported"
        )

    for node in nodes:
        node["component_id"] = rec.stable_component_id(str(node["ecosystem"]), str(node["name"]))
        if node.get("declared_range") and node.get("resolved_version"):
            outcome = satisfies(str(node["resolved_version"]), str(node["declared_range"]))
            if outcome is False:
                mismatches.append(
                    {
                        "component_id": node["component_id"],
                        "name": node["name"],
                        "ecosystem": node["ecosystem"],
                        "declared_range": node["declared_range"],
                        "resolved_version": node["resolved_version"],
                        "reason": "resolved version does not satisfy declared range",
                    }
                )
        elif (
            node.get("declared_range")
            and node.get("direct")
            and node.get("source_kind") == "registry"
            and not node.get("resolved_version")
        ):
            mismatches.append(
                {
                    "component_id": node["component_id"],
                    "name": node["name"],
                    "ecosystem": node["ecosystem"],
                    "declared_range": node["declared_range"],
                    "resolved_version": None,
                    "reason": "declared dependency has no resolved version in the available lockfile",
                }
            )
    deduped_mismatches: dict[str, dict[str, Any]] = {}
    for mismatch in mismatches:
        deduped_mismatches[str(mismatch["component_id"]) + "|" + str(mismatch["reason"])] = mismatch
    mismatches = list(deduped_mismatches.values())
    deduped_nodes: dict[str, dict[str, Any]] = {}
    for node in nodes:
        deduped_nodes[str(node["component_id"]) + "|" + str(node.get("scope"))] = node
    return {
        "root_name": root.name,
        "manifests": sorted(set(manifests)),
        "nodes": sorted(deduped_nodes.values(), key=lambda item: (str(item["ecosystem"]), str(item["name"]))),
        "mismatches": mismatches,
        "unsupported": sorted(set(unsupported)),
        "errors": errors,
    }
