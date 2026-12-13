from __future__ import annotations

import re
import secrets
import unicodedata
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

SCHEMA_VERSION = 1
TRACKING_STATES = {"tracked", "ignored", "paused"}
CONFIDENCES = {"verified", "inferred", "unknown"}
KINDS = {"installed-tool", "application", "repository", "project", "dependency", "environment", "container", "explicit"}
MAINTENANCE_OUTCOMES = {
    "planned",
    "denied",
    "approved",
    "started",
    "succeeded",
    "failed",
    "partial",
    "rolled_back",
    "skipped",
}
_SECRET_KEY_RE = re.compile(r"(token|secret|password|passwd|api[_-]?key|authorization|cookie)", re.IGNORECASE)


def now_iso(now: datetime | None = None) -> str:
    moment = now or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def slugify(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", str(text)).strip().lower()
    normalized = normalized.replace("@", "at-").replace("/", "-").replace("\\", "-")
    normalized = re.sub(r"[^a-z0-9._-]+", "-", normalized)
    return re.sub(r"-{2,}", "-", normalized).strip("-._")


def strip_url_credentials(url: str) -> str:
    try:
        parts = urlsplit(str(url))
    except ValueError:
        return str(url)
    if not parts.hostname:
        return str(url)
    host = parts.hostname
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = host
    if parts.port:
        netloc = f"{host}:{parts.port}"
    return urlunsplit(
        (parts.scheme.lower(), netloc, parts.path.rstrip("/") if parts.path != "/" else parts.path, "", "")
    )


def normalize_package_name(ecosystem: str, name: str) -> str:
    text = unicodedata.normalize("NFKC", str(name)).strip()
    eco = ecosystem.lower()
    if eco in ("pypi", "python", "pip"):
        return re.sub(r"[-_.]+", "-", text.lower())
    if eco in ("npm", "node", "pnpm", "yarn"):
        return text.lower()
    if eco in ("crates", "cargo", "rust"):
        return text.lower()
    return text


def normalize_source_id(source_kind: str, source_id: str) -> str:
    text = str(source_id).strip()
    kind = source_kind.lower()
    if kind.startswith("github"):
        text = strip_url_credentials(text)
        text = re.sub(r"^https?://github\.com/", "", text, flags=re.IGNORECASE)
        text = text.removesuffix(".git").strip("/")
        parts = [part for part in text.split("/") if part]
        if len(parts) >= 2:
            return f"{parts[0].lower()}/{parts[1].lower()}"
        return text.lower()
    if "://" in text:
        return strip_url_credentials(text)
    return text


def stable_component_id(ecosystem: str, name: str) -> str:
    eco = slugify(ecosystem) or "unknown"
    normalized = normalize_package_name(ecosystem, name)
    if "://" in normalized:
        normalized = strip_url_credentials(normalized)
    if "://" in normalized or normalized.lower().startswith("git@"):
        normalized = (
            strip_url_credentials(normalized.replace("git@", "ssh://", 1))
            if normalized.lower().startswith("git@")
            else normalized
        )
        return f"{eco}:url:{slugify(normalized)}"
    return f"{eco}:{slugify(normalized)}"


def release_dedup_key(source_kind: str, source_id: str, version_original: str, channel: str) -> str:
    return ":".join(
        [
            slugify(source_kind),
            slugify(normalize_source_id(source_kind, source_id)),
            str(version_original).strip(),
            slugify(channel or "stable"),
        ]
    )


def release_record_id(source_kind: str, source_id: str, version_original: str, channel: str) -> str:
    return f"rel:{release_dedup_key(source_kind, source_id, version_original, channel)}"


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if _SECRET_KEY_RE.search(str(key)):
                result[str(key)] = "[redacted]"
            elif isinstance(item, str) and "://" in item:
                result[str(key)] = strip_url_credentials(item)
            else:
                result[str(key)] = redact(item)
        return result
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, str) and "://" in value:
        return re.sub(
            r"[A-Za-z][A-Za-z0-9+.-]*://[^\s\"']+", lambda match: strip_url_credentials(match.group(0)), value
        )
    return value


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def _require_str(record: dict[str, Any], field: str, errors: list[str]) -> None:
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{field} must be a non-empty string")


def validate_inventory(record: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for field in ("id", "kind", "ecosystem", "name", "tracking_state", "confidence"):
        _require_str(record, field, errors)
    if not errors:
        if record["kind"] not in KINDS:
            errors.append(f"kind must be one of {sorted(KINDS)}")
        if record["tracking_state"] not in TRACKING_STATES:
            errors.append(f"tracking_state must be one of {sorted(TRACKING_STATES)}")
        if record["confidence"] not in CONFIDENCES:
            errors.append(f"confidence must be one of {sorted(CONFIDENCES)}")
    version = record.get("observed_version")
    if version is not None and not isinstance(version, str):
        errors.append("observed_version must be a string or null")
    for field in ("first_observed", "last_observed"):
        _require_str(record, field, errors)
    evidence = record.get("evidence")
    if not isinstance(evidence, dict) or not evidence:
        errors.append("evidence must be a non-empty object")
    if "dependencies" in record and not isinstance(record["dependencies"], list):
        errors.append("dependencies must be a list")
    if "source" in record and record["source"] is not None and not isinstance(record["source"], dict):
        errors.append("source must be an object or null")
    return errors


def validate_release(record: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for field in ("id", "component_id", "source_kind", "source_id", "version_original", "channel", "discovered_at"):
        _require_str(record, field, errors)
    if not isinstance(record.get("is_prerelease"), bool):
        errors.append("is_prerelease must be a boolean")
    if not isinstance(record.get("yanked"), bool):
        errors.append("yanked must be a boolean")
    published = record.get("published_at")
    if published is not None and not isinstance(published, str):
        errors.append("published_at must be a string or null")
    evidence = record.get("evidence")
    if not isinstance(evidence, dict) or not evidence:
        errors.append("evidence must be a non-empty object")
    return errors


def validate_maintenance(record: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for field in ("id", "component_id", "action", "outcome", "occurred_at"):
        _require_str(record, field, errors)
    if record.get("outcome") not in MAINTENANCE_OUTCOMES:
        errors.append(f"outcome must be one of {sorted(MAINTENANCE_OUTCOMES)}")
    if not isinstance(record.get("tests"), list):
        errors.append("tests must be a list")
    approval = record.get("approval")
    if approval is not None and not isinstance(approval, dict):
        errors.append("approval must be an object or null")
    return errors


def make_inventory(
    *,
    ecosystem: str,
    name: str,
    kind: str = "installed-tool",
    observed_version: str | None = None,
    confidence: str = "verified",
    tracking_state: str = "tracked",
    source: dict[str, Any] | None = None,
    evidence: dict[str, Any] | None = None,
    dependencies: list[str] | None = None,
    environment: str | None = None,
    observed_at: str | None = None,
    component_id: str | None = None,
) -> dict[str, Any]:
    stamp = observed_at or now_iso()
    record: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "id": component_id or stable_component_id(ecosystem, name),
        "kind": kind,
        "ecosystem": ecosystem.lower(),
        "name": strip_url_credentials(normalize_package_name(ecosystem, name))
        if "://" in str(name)
        else normalize_package_name(ecosystem, name),
        "observed_version": observed_version,
        "confidence": confidence,
        "tracking_state": tracking_state,
        "source": redact(source) if source else None,
        "evidence": redact(evidence or {"method": "explicit"}),
        "dependencies": list(dependencies or []),
        "environment": environment,
        "first_observed": stamp,
        "last_observed": stamp,
        "observation_count": 1,
    }
    errors = validate_inventory(record)
    if errors:
        raise ValueError("; ".join(errors))
    return record


def make_release(
    *,
    component_id: str,
    source_kind: str,
    source_id: str,
    version_original: str,
    channel: str = "stable",
    is_prerelease: bool = False,
    yanked: bool = False,
    published_at: str | None = None,
    discovered_at: str | None = None,
    evidence: dict[str, Any] | None = None,
    changelog_url: str | None = None,
    advisories: list[str] | None = None,
) -> dict[str, Any]:
    normalized_source = normalize_source_id(source_kind, source_id)
    record: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "id": release_record_id(source_kind, normalized_source, version_original, channel),
        "component_id": component_id,
        "source_kind": source_kind.lower(),
        "source_id": normalized_source,
        "version_original": str(version_original).strip(),
        "channel": channel,
        "is_prerelease": bool(is_prerelease),
        "yanked": bool(yanked),
        "published_at": published_at,
        "discovered_at": discovered_at or now_iso(),
        "evidence": redact(evidence or {"method": "registry"}),
        "changelog_url": strip_url_credentials(changelog_url) if changelog_url else None,
        "advisories": list(advisories or []),
        "compatibility_observations": [],
    }
    errors = validate_release(record)
    if errors:
        raise ValueError("; ".join(errors))
    return record


def make_maintenance(
    *,
    component_id: str,
    action: str,
    outcome: str,
    occurred_at: str | None = None,
    old_version: str | None = None,
    target_version: str | None = None,
    reason: str | None = None,
    release_ref: str | None = None,
    approval: dict[str, Any] | None = None,
    affected_files: list[str] | None = None,
    tests: list[dict[str, Any]] | None = None,
    verification: dict[str, Any] | None = None,
    rollback: dict[str, Any] | None = None,
    event_id: str | None = None,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "id": event_id or new_id("mnt"),
        "component_id": component_id,
        "action": action,
        "outcome": outcome,
        "occurred_at": occurred_at or now_iso(),
        "old_version": old_version,
        "target_version": target_version,
        "reason": redact(reason) if reason else None,
        "release_ref": release_ref,
        "approval": redact(approval) if approval else None,
        "affected_files": list(affected_files or []),
        "tests": redact(list(tests or [])),
        "verification": redact(verification) if verification else None,
        "rollback": redact(rollback) if rollback else None,
    }
    errors = validate_maintenance(record)
    if errors:
        raise ValueError("; ".join(errors))
    return record
