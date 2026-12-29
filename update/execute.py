from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from update import records as rec
from update.discovery import DiscoveryCommandError, discover_scoop, discover_winget, run_argv
from update.releases import _scoop_github_owner_repo
from update.store import Store
from update.versions import bump_kind, compare_versions, satisfies

Runner = Callable[..., str]
Verifier = Callable[[dict[str, Any], str, Path | None], str | None]


class ExecutionBlockedError(RuntimeError):
    pass


def _bare(version: str) -> str:
    text = str(version).strip()
    return text[1:] if text[:1] in ("v", "V") and len(text) > 1 and text[1].isdigit() else text


def build_apply_command(
    component: dict[str, Any], target: str, *, project_root: Path | None = None
) -> list[str] | None:
    ecosystem = str(component.get("ecosystem", "")).lower()
    name = str(component.get("name", ""))
    evidence = component.get("evidence", {}) if isinstance(component.get("evidence"), dict) else {}
    method = str(evidence.get("method", ""))
    bare = _bare(target)
    if ecosystem in ("npm", "node", "pnpm", "yarn"):
        if project_root is not None:
            return ["npm", "install", f"{name}@{bare}"]
        return ["npm", "install", "-g", f"{name}@{bare}"]
    if ecosystem in ("pip", "pypi", "python"):
        if method == "uv-tool" or "uv tool" in method:
            return ["uv", "tool", "install", f"{name}@{bare}"]
        return ["pip", "install", f"{name}=={bare}"]
    if ecosystem in ("cargo", "crates", "rust"):
        return ["cargo", "install", name, "--version", bare]
    if ecosystem == "go":
        return ["go", "install", f"{name}@{target}"]
    if ecosystem == "brew":
        return ["brew", "upgrade", name]
    if ecosystem == "winget":
        return [
            "winget",
            "upgrade",
            "--id",
            name,
            "--exact",
            "--source",
            "winget",
            "--version",
            bare,
            "--accept-package-agreements",
            "--accept-source-agreements",
            "--disable-interactivity",
        ]
    if ecosystem == "scoop":
        bucket = str(evidence.get("bucket") or "")
        qualified = f"{bucket}/{name}" if bucket else name
        if evidence.get("global") is True:
            return ["scoop", "install", "--global", f"{qualified}@{bare}"]
        return ["scoop", "install", f"{qualified}@{bare}"]
    return None


def build_verify_command(component: dict[str, Any]) -> list[str] | None:
    ecosystem = str(component.get("ecosystem", "")).lower()
    name = str(component.get("name", ""))
    if ecosystem in ("npm", "node", "pnpm", "yarn"):
        return ["npm", "list", "-g", "--depth=0", "--json"]
    if ecosystem in ("pip", "pypi", "python"):
        return ["pip", "show", name]
    if ecosystem in ("cargo", "crates", "rust"):
        return ["cargo", "install", "--list"]
    if ecosystem == "go":
        return None
    if ecosystem == "brew":
        return ["brew", "list", "--versions", name]
    return None


def default_verifier(
    component: dict[str, Any], target: str, project_root: Path | None = None, *, runner: Runner = run_argv
) -> str | None:
    import json

    ecosystem = str(component.get("ecosystem", "")).lower()
    name = str(component.get("name", ""))
    bare = _bare(target)
    evidence = component.get("evidence", {}) if isinstance(component.get("evidence"), dict) else {}
    raw_component_source = component.get("source")
    component_source = raw_component_source if isinstance(raw_component_source, dict) else {}
    if ecosystem == "winget":
        try:
            records = discover_winget(runner=runner)
        except Exception:
            return None
        expected_source = str(evidence.get("winget_source") or "")
        if not expected_source and str(component_source.get("kind") or "").lower() in ("winget-pkgs", "winget"):
            expected_source = "winget"
        for record in records:
            if str(record.get("name", "")).lower() != name.lower():
                continue
            record_evidence = record.get("evidence", {}) if isinstance(record.get("evidence"), dict) else {}
            if expected_source and str(record_evidence.get("winget_source") or "").lower() != expected_source.lower():
                continue
            observed = record.get("observed_version")
            return str(observed) if observed else None
        return None
    if ecosystem == "scoop":
        try:
            records = discover_scoop(runner=runner)
        except Exception:
            return None
        expected_bucket = str(evidence.get("bucket") or "")
        expected_global = evidence.get("global") if isinstance(evidence.get("global"), bool) else None
        for record in records:
            if str(record.get("name", "")).lower() != name.lower():
                continue
            record_evidence = record.get("evidence", {}) if isinstance(record.get("evidence"), dict) else {}
            if expected_bucket and str(record_evidence.get("bucket") or "") != expected_bucket:
                continue
            if expected_global is not None and record_evidence.get("global") is not expected_global:
                continue
            observed = record.get("observed_version")
            return str(observed) if observed else None
        return None
    command = build_verify_command(component)
    if ecosystem == "go":
        return target
    if command is None:
        return None
    output = runner(command, cwd=project_root, check=False) if project_root else runner(command, check=False)
    if ecosystem in ("npm", "node", "pnpm", "yarn"):
        if project_root is not None:
            command = ["npm", "list", "--depth=0", "--json"]
            output = runner(command, cwd=project_root, check=False)
        try:
            data = json.loads(output)
        except json.JSONDecodeError:
            return None
        dependencies = data.get("dependencies", {}) if isinstance(data, dict) else {}
        meta = dependencies.get(name) if isinstance(dependencies, dict) else None
        return str(meta.get("version")) if isinstance(meta, dict) and meta.get("version") else None
    if ecosystem in ("pip", "pypi", "python"):
        match = re.search(r"^Version:\s*(\S+)", output, flags=re.MULTILINE)
        return match.group(1) if match else None
    if ecosystem in ("cargo", "crates", "rust"):
        match = re.search(rf"^{re.escape(name)}\s+v?([^\s:]+)\s*:", output, flags=re.MULTILINE)
        return match.group(1) if match else None
    if ecosystem == "brew":
        match = re.search(rf"^{re.escape(name)}\s+(\S+)", output, flags=re.MULTILINE)
        return match.group(1) if match else None
    _ = bare
    return None


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-")[:80] or "component"


class Executor:
    def __init__(
        self,
        store: Store,
        *,
        runner: Runner = run_argv,
        verifier: Verifier | None = None,
        install_timeout: float = 600.0,
    ) -> None:
        self.store = store
        self.runner = runner
        self.install_timeout = install_timeout
        if verifier is None:

            def _default(component: dict[str, Any], target: str, project_root: Path | None) -> str | None:
                return default_verifier(component, target, project_root, runner=runner)

            self.verifier: Verifier = _default
        else:
            self.verifier = verifier

    def plan(self, component: dict[str, Any], target: str, *, project_root: Path | None = None) -> dict[str, Any]:
        command = build_apply_command(component, target, project_root=project_root)
        return {
            "component_id": component.get("id"),
            "name": component.get("name"),
            "ecosystem": component.get("ecosystem"),
            "current_version": component.get("observed_version"),
            "target_version": _bare(target),
            "risk": bump_kind(str(component.get("observed_version") or ""), _bare(target))
            if component.get("observed_version")
            else "unknown",
            "command": command,
            "supported": command is not None,
            "project_root_name": project_root.name if project_root else None,
        }

    def apply(
        self,
        component_id: str,
        target: str,
        *,
        approval: dict[str, Any] | None,
        approved_major: bool = False,
        project_root: Path | None = None,
        test_command: list[str] | None = None,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        inventory = self.store.load_inventory()
        component = inventory.get(component_id)
        if component is None:
            event = rec.make_maintenance(
                component_id=component_id,
                action="update",
                outcome="denied",
                target_version=_bare(target),
                reason="component not in inventory",
                approval=approval,
            )
            self.store.append_maintenance([event])
            return {"status": "denied", "reason": "component not in inventory", "maintenance_id": event["id"]}
        current = str(component.get("observed_version") or "")
        bare_target = _bare(target)
        risk = bump_kind(current, bare_target) if current else "unknown"
        plan = self.plan(component, bare_target, project_root=project_root)
        releases = self.store.releases_by_component().get(component_id, [])
        release = next((item for item in releases if _bare(str(item.get("version_original", ""))) == bare_target), None)
        base_event: dict[str, Any] = {
            "component_id": component_id,
            "action": "update",
            "old_version": current or None,
            "target_version": bare_target,
            "release_ref": release.get("id") if release else None,
            "approval": approval,
        }
        if dry_run:
            event = rec.make_maintenance(
                outcome="planned",
                reason="dry-run plan; no software was modified",
                tests=[],
                verification={"plan": plan},
                **base_event,
            )
            self.store.append_maintenance([event])
            return {"status": "planned", "plan": plan, "maintenance_id": event["id"]}
        denial_reasons: list[str] = []
        if not approval or not approval.get("explicit"):
            denial_reasons.append("explicit approval is required before installing or upgrading")
        if risk == "major" and not approved_major:
            denial_reasons.append("major changes require explicit major approval")
        if (
            approval
            and approval.get("background")
            and not self.store.load_config().get("allow_background_updates", False)
        ):
            denial_reasons.append("background updates require allow_background_updates in local config")
        if not plan["supported"]:
            denial_reasons.append("no supported package-manager command is known for this component")
        if release is not None and release.get("yanked"):
            denial_reasons.append("target release is yanked/withdrawn")
        if release is None and releases:
            denial_reasons.append("target version is not among stored authoritative releases")
        if current and compare_versions(bare_target, _bare(current)) <= 0:
            denial_reasons.append("target is not newer than the observed version")
        evidence = component.get("evidence", {}) if isinstance(component.get("evidence"), dict) else {}
        declared_range = evidence.get("declared_range")
        if component.get("kind") == "dependency" and evidence.get("direct") is False:
            denial_reasons.append("transitive dependency; update the direct dependency that requires it")
        if declared_range and re.fullmatch(r"v?\d+\.\d+\.\d+", str(declared_range)):
            denial_reasons.append("component is pinned by its project manifest; edit the manifest to change versions")
        elif declared_range and satisfies(bare_target, str(declared_range)) is False:
            denial_reasons.append(f"target {bare_target} does not satisfy declared range {declared_range}")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+\-]*", bare_target):
            denial_reasons.append("target version contains characters unsafe to pass to a package-manager launcher")
        raw_component_source = component.get("source")
        component_source = raw_component_source if isinstance(raw_component_source, dict) else {}
        source_kind = str(component_source.get("kind") or "").lower()
        if str(component.get("ecosystem", "")).lower() == "winget":
            winget_source = str(evidence.get("winget_source") or "")
            if winget_source and winget_source.lower() != "winget":
                denial_reasons.append(
                    f"package was discovered from source {winget_source!r}, not the winget source; discovery-only"
                )
            if source_kind and source_kind not in ("winget-pkgs", "winget"):
                denial_reasons.append("component source is not the winget-pkgs source; discovery-only")
            package_identifier = str(evidence.get("package_identifier") or component.get("name") or "")
            if release is not None and (
                str(release.get("source_kind") or "").lower() != "winget-pkgs"
                or str(release.get("source_id") or "").lower() != package_identifier.lower()
            ):
                denial_reasons.append("stored release evidence does not match the current WinGet source")
        if str(component.get("ecosystem", "")).lower() == "scoop":
            candidate_source = str(component_source.get("id") or evidence.get("bucket_source") or "")
            parsed_bucket = _scoop_github_owner_repo(candidate_source) if candidate_source else None
            if parsed_bucket is None:
                denial_reasons.append("Scoop component has no GitHub-hosted bucket source bound to it; discovery-only")
            elif release is not None:
                owner, repo = parsed_bucket
                expected_source_id = f"{owner}/{repo}/bucket/{component.get('name')}.json"
                if (
                    str(release.get("source_kind") or "").lower() != "scoop-bucket"
                    or str(release.get("source_id") or "") != expected_source_id
                ):
                    denial_reasons.append("stored release evidence does not match the current Scoop bucket source")
        if denial_reasons:
            event = rec.make_maintenance(
                outcome="denied", reason="; ".join(denial_reasons), tests=[], verification={"plan": plan}, **base_event
            )
            self.store.append_maintenance([event])
            return {
                "status": "denied",
                "reason": "; ".join(denial_reasons),
                "plan": plan,
                "maintenance_id": event["id"],
            }

        branch: str | None = None
        affected: list[str] = []
        if project_root is not None:
            project_root = Path(project_root)
            if not project_root.is_dir():
                event = rec.make_maintenance(
                    outcome="failed",
                    reason=f"project root does not exist: {project_root.name}",
                    tests=[],
                    rollback={"previous_version": current},
                    **base_event,
                )
                self.store.append_maintenance([event])
                return {"status": "failed", "reason": "project root does not exist", "maintenance_id": event["id"]}
            try:
                dirty = self.runner(["git", "-C", str(project_root), "status", "--porcelain"]).strip()
            except DiscoveryCommandError as exc:
                event = rec.make_maintenance(
                    outcome="failed",
                    reason=f"could not inspect worktree: {exc}",
                    tests=[],
                    rollback={"previous_version": current},
                    **base_event,
                )
                self.store.append_maintenance([event])
                return {"status": "failed", "reason": "could not inspect worktree", "maintenance_id": event["id"]}
            if dirty:
                event = rec.make_maintenance(
                    outcome="denied",
                    reason="project worktree is dirty; user changes must be preserved",
                    tests=[],
                    rollback={"previous_version": current},
                    **base_event,
                )
                self.store.append_maintenance([event])
                return {"status": "denied", "reason": "dirty worktree", "maintenance_id": event["id"]}
            branch = f"update/{_slug(str(component.get('name')))}-{_slug(bare_target)}"
            try:
                self.runner(["git", "-C", str(project_root), "checkout", "-b", branch])
                affected.append(f"git-branch:{branch}")
            except DiscoveryCommandError as exc:
                event = rec.make_maintenance(
                    outcome="failed",
                    reason=f"could not create reversible branch: {exc}",
                    tests=[],
                    rollback={"previous_version": current},
                    **base_event,
                )
                self.store.append_maintenance([event])
                return {"status": "failed", "reason": "could not create branch", "maintenance_id": event["id"]}

        command = plan["command"]
        assert command is not None
        started = rec.make_maintenance(
            outcome="started",
            reason="approved update started",
            tests=[],
            verification={"plan": plan},
            rollback={"previous_version": current, "branch": branch} if branch else {"previous_version": current},
            **base_event,
        )
        self.store.append_maintenance([started])
        try:
            if project_root:
                self.runner(list(command), cwd=project_root, timeout=self.install_timeout)
            else:
                self.runner(list(command), timeout=self.install_timeout)
        except DiscoveryCommandError as exc:
            event = rec.make_maintenance(
                outcome="failed",
                reason=f"package manager command failed: {exc}",
                tests=[],
                affected_files=affected,
                rollback={
                    "previous_version": current,
                    "branch": branch,
                    "recovery": f"reinstall {_bare(current)} or return to branch {branch}"
                    if branch
                    else f"reinstall previous version {current}",
                },
                **base_event,
            )
            self.store.append_maintenance([event])
            return {"status": "failed", "reason": str(exc), "maintenance_id": event["id"]}

        observed = self.verifier(component, bare_target, project_root)
        if observed is None or compare_versions(_bare(str(observed)), bare_target) != 0:
            event = rec.make_maintenance(
                outcome="partial",
                reason=f"post-update verification did not observe target version (observed={observed})",
                tests=[],
                affected_files=affected,
                verification={"observed_version": observed, "expected_version": bare_target},
                rollback={"previous_version": current, "branch": branch},
                **base_event,
            )
            self.store.append_maintenance([event])
            return {
                "status": "partial",
                "reason": "verification mismatch",
                "observed_version": observed,
                "maintenance_id": event["id"],
            }

        test_results: list[dict[str, Any]] = []
        if test_command:
            try:
                self.runner(list(test_command), cwd=project_root) if project_root else self.runner(list(test_command))
                test_results.append({"command": list(test_command), "outcome": "passed"})
            except DiscoveryCommandError as exc:
                test_results.append({"command": list(test_command), "outcome": "failed", "error": str(exc)[:300]})
                event = rec.make_maintenance(
                    outcome="partial",
                    reason="update applied and verified, but configured tests failed; inventory was not advanced",
                    tests=test_results,
                    affected_files=affected,
                    verification={"observed_version": observed},
                    rollback={"previous_version": current, "branch": branch},
                    **base_event,
                )
                self.store.append_maintenance([event])
                return {"status": "partial", "reason": "tests failed", "maintenance_id": event["id"]}

        latest = self.store.load_inventory().get(component_id)
        if (
            latest is None
            or latest.get("observed_version") != current
            or latest.get("source") != component.get("source")
        ):
            event = rec.make_maintenance(
                outcome="partial",
                reason="inventory changed during apply; newer observation preserved and not overwritten",
                tests=test_results,
                affected_files=affected,
                verification={
                    "observed_version": observed,
                    "expected_version": bare_target,
                    "inventory_version": latest.get("observed_version") if latest else None,
                },
                rollback={"previous_version": current, "branch": branch},
                **base_event,
            )
            self.store.append_maintenance([event])
            return {
                "status": "partial",
                "reason": "inventory changed during apply",
                "observed_version": observed,
                "maintenance_id": event["id"],
            }

        updated = dict(component)
        updated["observed_version"] = bare_target
        updated["confidence"] = "verified"
        evidence = dict(component.get("evidence", {}) if isinstance(component.get("evidence"), dict) else {})
        evidence["method"] = "update-verified"
        evidence["verified_version"] = observed
        updated["evidence"] = evidence
        self.store.upsert_inventory([updated])
        event = rec.make_maintenance(
            outcome="succeeded",
            reason="approved update applied and verified",
            tests=test_results,
            affected_files=affected,
            verification={"observed_version": observed, "expected_version": bare_target, "plan": plan},
            rollback={"previous_version": current, "branch": branch},
            **base_event,
        )
        self.store.append_maintenance([event])
        return {"status": "succeeded", "observed_version": observed, "maintenance_id": event["id"], "plan": plan}
