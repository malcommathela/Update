from __future__ import annotations

from functools import cmp_to_key
from typing import Any

from update.versions import bump_kind, channel_of, compare_versions, satisfies


def _release_version(release: dict[str, Any]) -> str:
    return str(release.get("version_original", "")).strip()


def _bare(version: str) -> str:
    text = str(version).strip()
    return text[1:] if text[:1] in ("v", "V") and len(text) > 1 and text[1].isdigit() else text


def eligible_candidate(
    releases: list[dict[str, Any]], current: str | None, *, allow_prerelease: bool = False
) -> dict[str, Any] | None:
    if not current:
        return None
    current_bare = _bare(current)
    current_channel = channel_of(current_bare)
    candidates: list[dict[str, Any]] = []
    for release in releases:
        if release.get("yanked"):
            continue
        version = _bare(_release_version(release))
        if compare_versions(version, current_bare) <= 0:
            continue
        release_channel = str(release.get("channel") or channel_of(version))
        is_pre = (
            bool(release.get("is_prerelease")) or release_channel == "prerelease" or channel_of(version) == "prerelease"
        )
        if is_pre and not allow_prerelease and current_channel != "prerelease":
            continue
        candidates.append(release)
    if not candidates:
        return None
    candidates.sort(key=lambda item: cmp_to_key(compare_versions)(_bare(_release_version(item))), reverse=True)
    return candidates[0]


def latest_stable(releases: list[dict[str, Any]]) -> dict[str, Any] | None:
    stable = [
        release
        for release in releases
        if not release.get("yanked")
        and not release.get("is_prerelease")
        and str(release.get("channel") or channel_of(_bare(_release_version(release)))) != "prerelease"
    ]
    if not stable:
        return None
    stable.sort(key=lambda item: cmp_to_key(compare_versions)(_bare(_release_version(item))), reverse=True)
    return stable[0]


def transitive_reason(component: dict[str, Any], direct: bool | None) -> str | None:
    evidence = component.get("evidence", {}) if isinstance(component.get("evidence"), dict) else {}
    if component.get("kind") == "dependency" and (direct is False or evidence.get("direct") is False):
        return "transitive dependency; update the direct dependency that requires it"
    return None


def evaluate_component(
    component: dict[str, Any],
    releases: list[dict[str, Any]] | None,
    *,
    advisories: list[str] | None = None,
    declared_range: str | None = None,
    pinned: bool = False,
    direct: bool | None = None,
    allow_prerelease: bool = False,
    allow_major: bool = False,
) -> dict[str, Any]:
    component_id = str(component.get("id", ""))
    current_raw = component.get("observed_version")
    current = _bare(str(current_raw)) if current_raw else None
    release_list = list(releases or [])
    advisory_ids = list(advisories or [])
    for release in release_list:
        for advisory in release.get("advisories", []) if isinstance(release.get("advisories"), list) else []:
            if str(advisory) not in advisory_ids:
                advisory_ids.append(str(advisory))
    finding: dict[str, Any] = {
        "component_id": component_id,
        "name": component.get("name"),
        "ecosystem": component.get("ecosystem"),
        "kind": component.get("kind"),
        "current_version": current,
        "candidate_version": None,
        "latest_stable_version": None,
        "risk": "unknown",
        "status": "unknown",
        "action_required": False,
        "requires_major_approval": False,
        "reasons": [],
        "uncertainty": [],
        "blocked_reasons": [],
        "advisories": advisory_ids,
        "declared_range": declared_range,
        "pinned": bool(pinned),
        "direct": direct,
    }
    if component.get("tracking_state") == "ignored":
        finding["status"] = "ignored"
        finding["blocked_reasons"].append("tracking state is ignored")
        return finding
    if current is None:
        finding["uncertainty"].append("no observed current version")
        return finding
    if not release_list:
        finding["uncertainty"].append("no upstream releases are stored for this component")
        return finding
    stable = latest_stable(release_list)
    if stable:
        finding["latest_stable_version"] = _bare(_release_version(stable))
    candidate_release = eligible_candidate(release_list, current, allow_prerelease=allow_prerelease)
    yanked_newer = [
        _bare(_release_version(release))
        for release in release_list
        if release.get("yanked") and compare_versions(_bare(_release_version(release)), current) > 0
    ]
    if yanked_newer:
        finding["uncertainty"].append(
            f"newer yanked releases exist and were excluded: {', '.join(sorted(yanked_newer)[:5])}"
        )
    if candidate_release is None:
        if stable and compare_versions(_bare(_release_version(stable)), current) == 0:
            finding["status"] = "up-to-date"
            finding["risk"] = "none"
            finding["reasons"].append("observed version equals the latest stable release")
        elif stable and compare_versions(_bare(_release_version(stable)), current) < 0:
            finding["status"] = "up-to-date"
            finding["risk"] = "none"
            finding["uncertainty"].append(
                "observed version is ahead of the latest stable release; no downgrade is proposed"
            )
        else:
            finding["status"] = "up-to-date"
            finding["risk"] = "none"
            finding["uncertainty"].append("no eligible newer stable release was found")
        return finding
    candidate = _bare(_release_version(candidate_release))
    finding["candidate_version"] = candidate
    finding["candidate_release_id"] = candidate_release.get("id")
    risk = bump_kind(current, candidate)
    finding["risk"] = risk
    finding["reasons"].append(f"authorized upstream release {candidate} is newer than observed {current}")
    if candidate_release.get("is_prerelease") or str(candidate_release.get("channel")) == "prerelease":
        finding["reasons"].append("candidate is a prerelease and the component currently tracks prereleases")
        if risk == "unknown":
            finding["risk"] = "prerelease"
    if advisory_ids:
        finding["reasons"].append(f"authoritative advisories affect this component: {', '.join(advisory_ids)}")
    if risk == "major":
        finding["requires_major_approval"] = True
        finding["reasons"].append("major version change may contain breaking changes")
        if not allow_major:
            finding["blocked_reasons"].append("major changes require explicit major approval")
    if pinned:
        finding["blocked_reasons"].append("component is pinned")
    transitive = transitive_reason(component, direct)
    if transitive:
        finding["blocked_reasons"].append(transitive)
    if declared_range:
        outcome = satisfies(candidate, declared_range)
        if outcome is False:
            finding["blocked_reasons"].append(f"candidate {candidate} does not satisfy declared range {declared_range}")
    if finding["blocked_reasons"]:
        finding["status"] = "blocked"
        finding["action_required"] = False
    else:
        finding["status"] = "recommended"
        finding["action_required"] = True
    return finding


def evaluate_all(
    inventory: dict[str, dict[str, Any]],
    releases_by_component: dict[str, list[dict[str, Any]]],
    *,
    constraints: dict[str, dict[str, Any]] | None = None,
    advisories_by_component: dict[str, list[str]] | None = None,
    allow_prerelease: bool = False,
    allow_major: bool = False,
) -> list[dict[str, Any]]:
    constraints = constraints or {}
    advisories_by_component = advisories_by_component or {}
    findings: list[dict[str, Any]] = []
    for component_id in sorted(inventory):
        component = inventory[component_id]
        constraint = constraints.get(component_id, {})
        findings.append(
            evaluate_component(
                component,
                releases_by_component.get(component_id, []),
                advisories=advisories_by_component.get(component_id, []),
                declared_range=constraint.get("declared_range"),
                pinned=bool(constraint.get("pinned", False)),
                direct=constraint.get("direct"),
                allow_prerelease=allow_prerelease,
                allow_major=allow_major,
            )
        )
    return findings
