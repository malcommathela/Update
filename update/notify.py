from __future__ import annotations

import hashlib
import json
from typing import Any

from update import records as rec
from update.store import Store


def finding_id(finding: dict[str, Any]) -> str:
    material = "|".join(
        [
            str(finding.get("component_id", "")),
            str(finding.get("candidate_version") or ""),
            str(finding.get("status", "")),
            ",".join(sorted(str(item) for item in finding.get("advisories", []))),
        ]
    )
    return "find-" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def persist_findings(
    state: dict[str, Any], findings: list[dict[str, Any]], *, observed_at: str | None = None
) -> dict[str, int]:
    stamp = observed_at or rec.now_iso()
    existing: dict[str, dict[str, Any]] = {
        str(item.get("finding_id")): item for item in state.get("findings", []) if isinstance(item, dict)
    }
    added = 0
    updated = 0
    for finding in findings:
        key = finding_id(finding)
        stored = dict(finding)
        stored["finding_id"] = key
        if key in existing:
            previous = existing[key]
            stored["acknowledged"] = bool(previous.get("acknowledged", False))
            stored["first_seen"] = previous.get("first_seen", stamp)
            stored["last_seen"] = stamp
            existing[key] = stored
            updated += 1
        else:
            stored["acknowledged"] = False
            stored["first_seen"] = stamp
            stored["last_seen"] = stamp
            existing[key] = stored
            added += 1
    state["findings"] = sorted(
        existing.values(),
        key=lambda item: (str(item.get("component_id", "")), str(item.get("candidate_version") or "")),
    )
    return {"added": added, "updated": updated, "total": len(existing)}


def acknowledge_findings(
    state: dict[str, Any],
    *,
    component_id: str | None = None,
    finding_key: str | None = None,
    all_unacknowledged: bool = False,
) -> int:
    count = 0
    for item in state.get("findings", []):
        if item.get("acknowledged"):
            continue
        if (
            all_unacknowledged
            or (component_id and item.get("component_id") == component_id)
            or (finding_key and item.get("finding_id") == finding_key)
        ):
            item["acknowledged"] = True
            item["acknowledged_at"] = rec.now_iso()
            count += 1
    return count


def pending_findings(state: dict[str, Any], *, actionable_only: bool = True) -> list[dict[str, Any]]:
    findings = [item for item in state.get("findings", []) if isinstance(item, dict) and not item.get("acknowledged")]
    if actionable_only:
        findings = [
            item for item in findings if item.get("status") in ("recommended", "blocked") or item.get("advisories")
        ]
    return findings


def notify_lines(state: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for finding in pending_findings(state):
        name = finding.get("name") or finding.get("component_id")
        if finding.get("status") == "recommended":
            lines.append(
                f"Update: {name} {_f(finding.get('current_version'))} -> {_f(finding.get('candidate_version'))} ({finding.get('risk', 'unknown')}) is available; run `update plan`."
            )
        elif finding.get("status") == "blocked":
            lines.append(
                f"Update: {name} has a blocked recommendation ({'; '.join(finding.get('blocked_reasons', []))})."
            )
        if finding.get("advisories"):
            lines.append(
                f"Update: {name} has authoritative advisories: {', '.join(str(item) for item in finding['advisories'])}."
            )
    return lines


def _f(value: Any) -> str:
    return str(value) if value else "unknown"


TERMINAL_OUTCOMES = {"succeeded", "failed", "partial", "denied", "rolled_back", "skipped", "planned"}


def interrupted_starts(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    open_starts: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for event in events:
        key = (
            str(event.get("component_id", "")),
            str(event.get("action", "")),
            str(event.get("target_version") or ""),
        )
        outcome = str(event.get("outcome", ""))
        if outcome == "started":
            open_starts.setdefault(key, []).append(event)
        elif outcome in TERMINAL_OUTCOMES and open_starts.get(key):
            open_starts[key].pop(0)
    return [event for pending in open_starts.values() for event in pending]


def build_report(store: Store) -> dict[str, Any]:
    inventory = store.load_inventory()
    releases = store.load_releases()
    maintenance = store.load_maintenance()
    with store.locked():
        state = store.load_state()
    findings = state.get("findings", [])
    by_status: dict[str, list[dict[str, Any]]] = {}
    for finding in findings:
        by_status.setdefault(str(finding.get("status", "unknown")), []).append(finding)
    outdated = [
        item
        for item in inventory.values()
        if item.get("id") in {str(f.get("component_id")) for f in by_status.get("recommended", [])}
    ]
    advisories = [finding for finding in findings if finding.get("advisories")]
    latest_outcomes: dict[str, str] = {}
    for event in maintenance:
        latest_outcomes[str(event.get("component_id", ""))] = str(event.get("outcome", ""))
    return {
        "schema_version": rec.SCHEMA_VERSION,
        "generated_at": rec.now_iso(),
        "inventory_count": len(inventory),
        "release_count": len(releases),
        "inventory": [inventory[key] for key in sorted(inventory)],
        "outdated": sorted(outdated, key=lambda item: str(item.get("id"))),
        "findings": findings,
        "recommended": by_status.get("recommended", []),
        "blocked": by_status.get("blocked", []),
        "up_to_date": by_status.get("up-to-date", []),
        "unknown": by_status.get("unknown", []),
        "advisories": advisories,
        "approved": [event for event in maintenance if event.get("outcome") in ("approved", "started")],
        "attempted": [event for event in maintenance if event.get("action") == "update"],
        "verified": [event for event in maintenance if event.get("outcome") == "succeeded"],
        "interrupted": interrupted_starts(maintenance),
        "maintenance_tail": maintenance[-50:],
        "latest_outcomes": latest_outcomes,
    }


def render_report(report: dict[str, Any], fmt: str = "text") -> str:
    if fmt == "json":
        return json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False)
    lines: list[str] = []
    if fmt == "markdown":
        lines.extend(["# Update report", "", f"Generated: {report.get('generated_at')}", ""])
        lines.append(f"- Inventory components: {report.get('inventory_count')}")
        lines.append(f"- Stored upstream releases: {report.get('release_count')}")
        lines.append("")
        lines.append("## Discovered inventory")
        for item in report.get("inventory", []):
            lines.append(
                f"- {item.get('name')} ({item.get('ecosystem')}) version={item.get('observed_version')} confidence={item.get('confidence')}"
            )
        lines.append("")
        lines.append("## Recommended updates")
        for finding in report.get("recommended", []):
            lines.append(
                f"- {finding.get('name')}: {finding.get('current_version')} -> {finding.get('candidate_version')} ({finding.get('risk')})"
            )
        if not report.get("recommended"):
            lines.append("- none")
        lines.append("")
        lines.append("## Blocked updates")
        for finding in report.get("blocked", []):
            lines.append(f"- {finding.get('name')}: {'; '.join(finding.get('blocked_reasons', []))}")
        if not report.get("blocked"):
            lines.append("- none")
        lines.append("")
        lines.append("## Advisories")
        for finding in report.get("advisories", []):
            lines.append(f"- {finding.get('name')}: {', '.join(str(item) for item in finding.get('advisories', []))}")
        if not report.get("advisories"):
            lines.append("- none")
        lines.append("")
        lines.append("## Interrupted updates")
        for event in report.get("interrupted", []):
            lines.append(
                f"- {event.get('occurred_at')} {event.get('component_id')} {event.get('action')} "
                "started with no terminal outcome; reconcile with the package manager"
            )
        if not report.get("interrupted"):
            lines.append("- none")
        lines.append("")
        lines.append("## Maintenance history (latest)")
        for event in report.get("maintenance_tail", [])[-10:]:
            lines.append(
                f"- {event.get('occurred_at')} {event.get('component_id')} {event.get('action')}={event.get('outcome')}"
            )
        if not report.get("maintenance_tail"):
            lines.append("- none")
        lines.append("")
        return "\n".join(lines)
    lines.append(f"Update report ({report.get('generated_at')})")
    lines.append(
        f"Inventory: {report.get('inventory_count')} components; stored releases: {report.get('release_count')}"
    )
    lines.append("Discovered:")
    for item in report.get("inventory", []):
        lines.append(
            f"  {item.get('name')} ({item.get('ecosystem')}) {_f(item.get('observed_version'))} [{item.get('confidence')}]"
        )
    lines.append("Recommended:")
    for finding in report.get("recommended", []):
        lines.append(
            f"  {finding.get('name')}: {_f(finding.get('current_version'))} -> {_f(finding.get('candidate_version'))} ({finding.get('risk')})"
        )
    if not report.get("recommended"):
        lines.append("  none")
    lines.append("Blocked:")
    for finding in report.get("blocked", []):
        lines.append(f"  {finding.get('name')}: {'; '.join(finding.get('blocked_reasons', []))}")
    if not report.get("blocked"):
        lines.append("  none")
    lines.append("Advisories:")
    for finding in report.get("advisories", []):
        lines.append(f"  {finding.get('name')}: {', '.join(str(item) for item in finding.get('advisories', []))}")
    if not report.get("advisories"):
        lines.append("  none")
    lines.append("Verified updates:")
    lines.append(f"  {len(report.get('verified', []))} succeeded in maintenance history")
    lines.append("Interrupted updates:")
    for event in report.get("interrupted", []):
        lines.append(
            f"  {event.get('occurred_at')} {event.get('component_id')} {event.get('action')} "
            "started with no terminal outcome; reconcile with the package manager"
        )
    if not report.get("interrupted"):
        lines.append("  none")
    lines.append("Maintenance (latest):")
    for event in report.get("maintenance_tail", [])[-10:]:
        lines.append(
            f"  {event.get('occurred_at')} {event.get('component_id')} {event.get('action')}={event.get('outcome')}"
        )
    if not report.get("maintenance_tail"):
        lines.append("  none")
    return "\n".join(lines) + "\n"
