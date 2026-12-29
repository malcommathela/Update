from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from update import __version__, discovery
from update import harness as harness_mod
from update import records as rec
from update.deps import analyze_project
from update.evaluate import evaluate_all
from update.execute import Executor, build_apply_command
from update.notify import (
    acknowledge_findings,
    build_report,
    interrupted_starts,
    notify_lines,
    persist_findings,
    render_report,
)
from update.releases import (
    OfflineError,
    RateLimitedError,
    ReleaseSourceError,
    UnsupportedSourceError,
    fetch_component_releases,
    osv_advisories,
)
from update.schedule import SessionLockHeld, due_windows, run_due_check, session_lock, validate_config
from update.store import Store
from update.versions import satisfies


def repo_root() -> Path | None:
    candidate = Path(__file__).resolve().parents[1]
    return candidate if (candidate / "pyproject.toml").is_file() else None


def get_store(workspace: str | None) -> Store:
    store = Store(Path(workspace) if workspace else None, repo_root=repo_root())
    store.ensure_init()
    return store


def constraints_from_analysis(analyses: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    constraints: dict[str, dict[str, Any]] = {}
    for analysis in analyses:
        for node in analysis.get("nodes", []):
            if not node.get("direct") or not node.get("declared_range"):
                continue
            declared = str(node["declared_range"])
            pinned = bool(__import__("re").fullmatch(r"v?\d+\.\d+\.\d+", declared))
            constraints.setdefault(
                str(node["component_id"]), {"declared_range": declared, "pinned": pinned, "direct": True}
            )
    return constraints


def constraints_from_inventory(inventory: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    constraints: dict[str, dict[str, Any]] = {}
    for component_id, component in inventory.items():
        if component.get("kind") != "dependency":
            continue
        evidence = component.get("evidence", {}) if isinstance(component.get("evidence"), dict) else {}
        declared = evidence.get("declared_range")
        direct = evidence.get("direct")
        if declared is None and direct is not False:
            continue
        pinned = bool(declared and __import__("re").fullmatch(r"v?\d+\.\d+\.\d+", str(declared)))
        constraints[str(component_id)] = {
            "declared_range": str(declared) if declared is not None else None,
            "pinned": pinned,
            "direct": direct if isinstance(direct, bool) else None,
        }
    return constraints


def merged_constraints(
    inventory: dict[str, dict[str, Any]], analyses: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    return {**constraints_from_inventory(inventory), **constraints_from_analysis(analyses)}


def upsert_dependency_nodes(store: Store, analyses: list[dict[str, Any]]) -> int:
    all_nodes: list[dict[str, Any]] = []
    for analysis in analyses:
        all_nodes.extend(analysis.get("nodes", []))
    records: list[dict[str, Any]] = []
    source_kind_by_ecosystem = {
        "npm": "npm-registry",
        "pip": "pypi-registry",
        "cargo": "crates-registry",
        "go": "go-proxy",
    }
    for node in all_nodes:
        ecosystem = str(node.get("ecosystem", "unknown"))
        name = str(node.get("name", ""))
        if not name:
            continue
        source = None
        if node.get("source_kind") == "registry" and ecosystem in source_kind_by_ecosystem:
            source = {"kind": source_kind_by_ecosystem[ecosystem], "id": name}
        records.append(
            rec.make_inventory(
                ecosystem=ecosystem,
                name=name,
                kind="dependency",
                observed_version=str(node["resolved_version"]) if node.get("resolved_version") else None,
                confidence="verified" if node.get("resolved_version") else "inferred",
                source=source,
                evidence={
                    "method": "dependency-analysis",
                    "manifest": node.get("manifest"),
                    "declared_range": node.get("declared_range"),
                    "resolved_version": node.get("resolved_version"),
                    "scope": node.get("scope"),
                    "direct": bool(node.get("direct")),
                    "source_kind": node.get("source_kind"),
                    "project": analysis_root_name(analyses, node),
                },
            )
        )
    if records:
        store.upsert_inventory(records)
    return len(records)


def analysis_root_name(analyses: list[dict[str, Any]], node: dict[str, Any]) -> str | None:
    for analysis in analyses:
        if node in analysis.get("nodes", []):
            return str(analysis.get("root_name"))
    return None


def run_check_pipeline(
    store: Store,
    *,
    transport: Any = None,
    offline: bool = False,
    discovered: list[dict[str, Any]] | None = None,
    project_paths: list[Path] | None = None,
    store_dependencies: bool = True,
    discovery_failures: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {"offline": offline}
    if transport is not None:
        kwargs["transport"] = transport
    if discovered:
        store.upsert_inventory(discovered)
    analyses: list[dict[str, Any]] = []
    for project_path in project_paths or []:
        analyses.append(analyze_project(Path(project_path)))
    if analyses and store_dependencies:
        upsert_dependency_nodes(store, analyses)
    inventory = store.load_inventory()
    failures: list[dict[str, Any]] = []
    releases_added = 0
    releases_duplicates = 0
    advisories_by_component: dict[str, list[str]] = {}
    targets = (
        [
            component_id
            for component_id in sorted(inventory)
            if inventory[component_id].get("tracking_state") != "ignored"
        ]
        if not offline
        else []
    )

    def fetch_one(component_id: str) -> tuple[str, list[dict[str, Any]] | None, dict[str, Any] | None, list[str]]:
        component = inventory[component_id]
        try:
            fetched = fetch_component_releases(component, **kwargs)
        except RateLimitedError as exc:
            return (
                component_id,
                None,
                {
                    "component_id": component_id,
                    "kind": "rate-limited",
                    "error": str(exc),
                    "retry_after": exc.retry_after,
                },
                [],
            )
        except OfflineError as exc:
            return component_id, None, {"component_id": component_id, "kind": "offline", "error": str(exc)}, []
        except UnsupportedSourceError as exc:
            return component_id, None, {"component_id": component_id, "kind": "unsupported", "error": str(exc)}, []
        except ReleaseSourceError as exc:
            return component_id, None, {"component_id": component_id, "kind": "source-error", "error": str(exc)}, []
        except Exception as exc:
            return (
                component_id,
                None,
                {"component_id": component_id, "kind": "source-error", "error": str(exc)[:300]},
                [],
            )
        advisory_ids: list[str] = []
        current = component.get("observed_version")
        if current:
            ids, _error = osv_advisories(
                str(component.get("ecosystem", "")),
                str(component.get("name", "")),
                str(current),
                offline=offline,
                **({"transport": transport} if transport is not None else {}),
            )
            advisory_ids = ids
        return component_id, fetched, None, advisory_ids

    fetched_by_component: dict[str, list[dict[str, Any]]] = {}
    if len(targets) <= 1:
        results = [fetch_one(component_id) for component_id in targets]
    else:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(fetch_one, targets))
    for component_id, fetched, failure, advisory_ids in results:
        if failure is not None:
            failures.append(failure)
            continue
        if advisory_ids:
            advisories_by_component[component_id] = advisory_ids
        if fetched:
            fetched_by_component[component_id] = fetched
    for component_id in targets:
        fetched = fetched_by_component.get(component_id)
        if fetched:
            outcome = store.add_releases(fetched)
            releases_added += outcome["added"]
            releases_duplicates += outcome["duplicates"]
    config = store.load_config()
    findings = evaluate_all(
        store.load_inventory(),
        store.releases_by_component(),
        constraints=merged_constraints(store.load_inventory(), analyses),
        advisories_by_component=advisories_by_component,
        allow_prerelease=bool(config.get("allow_prerelease", False)),
    )
    with store.locked_state() as state:
        persist_outcome = persist_findings(state, findings)
        state["last_check"] = {"at": rec.now_iso(), "failures": len(failures), "offline": offline}
    recommended = [item for item in findings if item.get("status") == "recommended"]
    blocked = [item for item in findings if item.get("status") == "blocked"]
    event = rec.make_maintenance(
        component_id="workspace",
        action="check",
        outcome="succeeded" if not failures and not discovery_failures else "partial",
        reason=f"maintenance check evaluated {len(findings)} components; {len(recommended)} recommended, {len(blocked)} blocked, {len(failures)} source failures, {len(discovery_failures or [])} discovery failures",
        tests=[],
        verification={
            "findings": persist_outcome,
            "failures": failures,
            "discovery_failures": discovery_failures or [],
            "offline": offline,
            "projects_analyzed": len(analyses),
        },
    )
    store.append_maintenance([event])
    return {
        "components": len(findings),
        "releases_added": releases_added,
        "releases_duplicates": releases_duplicates,
        "failures": failures,
        "discovery_failures": discovery_failures or [],
        "recommended": recommended,
        "blocked": blocked,
        "findings": findings,
        "analyses": analyses,
        "maintenance_id": event["id"],
    }


def _save_window_outcome(store: Store, snapshot: dict[str, Any]) -> None:
    with store.locked_state() as state:
        state["windows"] = snapshot.get("windows", {})
        if "last_check" in snapshot:
            state["last_check"] = snapshot["last_check"]


def _auto_discover() -> tuple[list[dict[str, Any]] | None, list[dict[str, Any]]]:
    try:
        result = discovery.discover_installed()
    except Exception as exc:
        return None, [{"source": "discovery", "error": str(exc)[:300]}]
    records = list(result.get("records") or [])
    failures = list(result.get("failures") or [])
    return (records or None), failures


def _auto_check(store: Store, *, offline: bool = False) -> dict[str, Any]:
    discovered, failures = _auto_discover()
    return run_check_pipeline(store, offline=offline, discovered=discovered, discovery_failures=failures)


def _session_start(store: Store, harness_name: str, *, offline: bool = False) -> dict[str, Any]:
    config = validate_config(store.load_config())
    from datetime import datetime

    now = datetime.now().astimezone()
    check_summary: dict[str, Any] | None = None
    lock_held = False
    error_note: str | None = None
    try:
        if store.load_state().get("last_check") is None:
            with session_lock(store.root, harness_name):
                if store.load_state().get("last_check") is None:
                    summary = _auto_check(store, offline=offline)
                    check_summary = {"ran": True, "windows": ["initial"], "summary": summary}
        else:
            result = run_due_check(
                root=store.root,
                harness=harness_name,
                now=now,
                config=config,
                load_state=store.load_state,
                save_outcome=lambda snapshot: _save_window_outcome(store, snapshot),
                check=lambda: _auto_check(store, offline=offline),
            )
            if result.get("ran"):
                check_summary = result
    except SessionLockHeld:
        lock_held = True
    except Exception as exc:
        error_note = f"Update: maintenance check failed and will retry later ({type(exc).__name__})."
    state = store.load_state()
    lines = harness_mod.session_start_lines(state, check_summary=check_summary, lock_held=lock_held)
    if error_note:
        lines = [error_note, *lines]
    return {"lines": lines, "check_ran": bool(check_summary and check_summary.get("ran"))}


def _read_payload(payload_text: str | None) -> dict[str, Any]:
    text = payload_text
    if text is None:
        try:
            if not sys.stdin.isatty():
                text = sys.stdin.read()
        except (OSError, ValueError):
            text = None
    if not text or not str(text).strip():
        return {}
    try:
        data = json.loads(str(text))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _print_json(data: Any) -> None:
    print(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False))


def _cmd_init(args: argparse.Namespace) -> int:
    store = get_store(args.workspace)
    store.rebuild_catalogs()
    print(f"Initialized local Update workspace at {store.root}")
    print("Real inventory stays here, outside the product repository.")
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    store = get_store(args.workspace)
    config = validate_config(store.load_config())
    from update.schedule import resolve_timezone

    resolve_timezone(str(config.get("timezone", "local")))
    due = due_windows(__import__("datetime").datetime.now().astimezone(), config, store.load_state())
    harness_status: dict[str, Any] = {}
    for name in harness_mod.HARNESSES:
        binary = {
            "opencode": "opencode",
            "claude": "claude",
            "codex": "codex",
            "gemini": "gemini",
            "copilot": "copilot",
            "cursor": "cursor",
        }[name]
        harness_status[name] = {
            "binary": shutil.which(binary),
            "capability_status": harness_mod.CAPABILITIES[name]["status"],
        }
    data: dict[str, Any] = {
        "version": __version__,
        "python": sys.version.split()[0],
        "workspace": str(store.root),
        "inventory_components": len(store.load_inventory()),
        "stored_releases": len(store.load_releases()),
        "maintenance_events": len(store.load_maintenance()),
        "interrupted_updates": len(interrupted_starts(store.load_maintenance())),
        "config": config,
        "due_windows": [item.identity for item in due],
        "harnesses": harness_status,
    }
    if args.format == "json":
        _print_json(data)
    else:
        print(f"Update {data['version']} doctor")
        print(f"Python: {data['python']}")
        print(f"Workspace: {data['workspace']}")
        print(
            f"Inventory: {data['inventory_components']} components; releases: {data['stored_releases']}; maintenance events: {data['maintenance_events']}"
        )
        print(f"Due windows now: {', '.join(data['due_windows']) or 'none'}")
        print(
            f"Interrupted update starts with no terminal outcome: {data['interrupted_updates']} "
            "(reconcile with the package manager before retrying)"
        )
        for name, status in harness_status.items():
            print(f"Harness {name}: binary={status['binary'] or 'absent'} capability={status['capability_status']}")
    return 0


def _cmd_scan(args: argparse.Namespace) -> int:
    store = get_store(args.workspace)
    result = discovery.discover_installed()
    repo_result: dict[str, Any] = {"records": [], "failures": []}
    if not args.no_repos:
        roots = [Path(item) for item in args.root] if args.root else []
        if roots:
            repo_result = discovery.discover_repositories(roots)
    all_records = list(result["records"]) + list(repo_result["records"])
    outcome = store.upsert_inventory(all_records) if all_records else {"added": 0, "updated": 0, "version_held": 0}
    print(
        f"Scan complete: {outcome['added']} added, {outcome['updated']} updated, {outcome['version_held']} version(s) held pending verified observation."
    )
    for item in result.get("unsupported", []):
        print(f"Unsupported: {item}")
    for failure in result.get("failures", []) + repo_result.get("failures", []):
        print(f"Discovery failure [{failure.get('source')}]: {failure.get('error')}")
    return 0


def _cmd_register(args: argparse.Namespace) -> int:
    store = get_store(args.workspace)
    record = discovery.register_component(
        ecosystem=args.ecosystem,
        name=args.name,
        version=args.version,
        kind=args.kind,
        confidence=args.confidence,
        source_kind=args.source_kind,
        source_id=args.source_id,
    )
    store.upsert_inventory([record])
    print(f"Registered {record['id']} (confidence={record['confidence']}).")
    return 0


def _cmd_import(args: argparse.Namespace) -> int:
    store = get_store(args.workspace)
    data = json.loads(Path(args.file).read_text(encoding="utf-8-sig"))
    records = data.get("records", data) if isinstance(data, dict) else data
    if not isinstance(records, list):
        print("import file must contain a list of inventory records or an object with records", file=sys.stderr)
        return 2
    outcome = store.upsert_inventory([dict(item) for item in records if isinstance(item, dict)])
    print(f"Imported: {outcome['added']} added, {outcome['updated']} updated.")
    return 0


def _cmd_releases(args: argparse.Namespace) -> int:
    store = get_store(args.workspace)
    inventory = store.load_inventory()
    if args.component:
        targets = [args.component] if args.component in inventory else []
        if not targets:
            print(f"component not found: {args.component}", file=sys.stderr)
            return 2
    else:
        targets = sorted(inventory)
    added = 0
    duplicates = 0
    failures: list[dict[str, Any]] = []
    for component_id in targets:
        component = inventory[component_id]
        try:
            releases = fetch_component_releases(component, offline=args.offline)
        except Exception as exc:
            kind = (
                "rate-limited"
                if isinstance(exc, RateLimitedError)
                else "offline"
                if isinstance(exc, OfflineError)
                else "unsupported"
                if isinstance(exc, UnsupportedSourceError)
                else "source-error"
            )
            failures.append({"component_id": component_id, "kind": kind, "error": str(exc)})
            continue
        outcome = store.add_releases(releases)
        added += outcome["added"]
        duplicates += outcome["duplicates"]
    print(f"Releases: {added} added, {duplicates} duplicates skipped, {len(failures)} failures.")
    for failure in failures:
        print(f"Failure [{failure['kind']}] {failure['component_id']}: {failure['error']}")
    return 2 if failures else 0


def _cmd_deps(args: argparse.Namespace) -> int:
    store = get_store(args.workspace)
    analysis = analyze_project(Path(args.path))
    stored = 0
    if not args.no_store:
        stored = upsert_dependency_nodes(store, [analysis])
    if args.format == "json":
        _print_json({**analysis, "stored": stored})
    else:
        print(f"Project {analysis['root_name']}: {len(analysis['nodes'])} dependencies ({stored} stored locally).")
        for node in analysis["nodes"]:
            print(
                f"  {node['ecosystem']} {node['name']} declared={node.get('declared_range')} resolved={node.get('resolved_version')} direct={node.get('direct')} scope={node.get('scope')}"
            )
        for mismatch in analysis["mismatches"]:
            print(f"Mismatch: {mismatch['name']}: {mismatch['reason']}")
        for item in analysis["unsupported"]:
            print(f"Unsupported: {item}")
        for error in analysis["errors"]:
            print(f"Error [{error.get('file')}]: {error.get('error')}")
    return 1 if analysis["errors"] else 0


def _cmd_check(args: argparse.Namespace) -> int:
    store = get_store(args.workspace)
    discovered: list[dict[str, Any]] | None = None
    discovery_failures: list[dict[str, Any]] = []
    if args.scan:
        scan_result = discovery.discover_installed()
        discovered = list(scan_result["records"])
        discovery_failures.extend(scan_result.get("failures") or [])
        if args.root and not args.no_repos:
            repo_result = discovery.discover_repositories([Path(item) for item in args.root])
            discovered += list(repo_result["records"])
            discovery_failures.extend(repo_result.get("failures") or [])
    summary = run_check_pipeline(
        store,
        offline=args.offline,
        discovered=discovered,
        discovery_failures=discovery_failures or None,
        project_paths=[Path(item) for item in args.project] if args.project else None,
    )
    print(
        f"Check complete: {summary['components']} components, {summary['releases_added']} releases added, "
        f"{len(summary['recommended'])} recommended, {len(summary['blocked'])} blocked, {len(summary['failures'])} failures."
    )
    for failure in summary["failures"]:
        print(f"Failure [{failure['kind']}] {failure['component_id']}: {failure['error']}")
    for failure in summary.get("discovery_failures", []):
        print(f"Discovery failure [{failure.get('source')}]: {failure.get('error')}")
    return 2 if summary["failures"] or summary.get("discovery_failures") else 0


def _cmd_plan(args: argparse.Namespace) -> int:
    store = get_store(args.workspace)
    analyses = [analyze_project(Path(item)) for item in args.project] if args.project else []
    findings = evaluate_all(
        store.load_inventory(),
        store.releases_by_component(),
        constraints=merged_constraints(store.load_inventory(), analyses),
        allow_prerelease=bool(store.load_config().get("allow_prerelease", False)),
    )
    with store.locked_state() as state:
        persist_findings(state, findings)
    for finding in findings:
        if finding["status"] in ("recommended", "blocked"):
            print(
                f"{finding['name']}: {finding.get('current_version')} -> {finding.get('candidate_version')} [{finding['status']}/{finding['risk']}] {'; '.join(finding['reasons'] + finding['blocked_reasons'])}"
            )
            command = None
            component = store.load_inventory().get(str(finding["component_id"]))
            if component and finding.get("candidate_version"):
                command = build_apply_command(component, str(finding["candidate_version"]))
            if command:
                print(f"  planned command: {' '.join(command)}")
    if not any(item["status"] in ("recommended", "blocked") for item in findings):
        print("No actionable updates in stored inventory/releases. Run `update check` first.")
    return 0


def _cmd_update(args: argparse.Namespace) -> int:
    store = get_store(args.workspace)
    inventory = store.load_inventory()
    component = inventory.get(args.component)
    if component is None:
        print(f"component not found: {args.component}", file=sys.stderr)
        return 2
    findings = evaluate_all(
        inventory,
        store.releases_by_component(),
        constraints=constraints_from_inventory(inventory),
        allow_prerelease=bool(store.load_config().get("allow_prerelease", False)),
    )
    finding = next((item for item in findings if item["component_id"] == args.component), None)
    target = args.version or (
        str(finding["candidate_version"]) if finding and finding.get("candidate_version") else None
    )
    if not target:
        print("no candidate version found; run `update check` or pass --version", file=sys.stderr)
        return 2
    if finding:
        hard_blocks: list[str] = []
        if finding.get("pinned"):
            hard_blocks.append("component is pinned by its project manifest; edit the manifest to change versions")
        if finding.get("direct") is False:
            hard_blocks.append("transitive dependency; update the direct dependency that requires it")
        declared = finding.get("declared_range")
        if declared and not finding.get("pinned") and satisfies(target, str(declared)) is False:
            hard_blocks.append(f"target {target} does not satisfy declared range {declared}")
        if hard_blocks:
            print(f"Update blocked for {args.component}: {'; '.join(hard_blocks)}", file=sys.stderr)
            return 1
    approval = {"explicit": bool(args.approve), "background": bool(args.background), "approved_by": "cli-flag"}
    test_command = None
    if args.test_command:
        test_command = list(json.loads(args.test_command))
    elif store.load_config().get("test_command"):
        configured = store.load_config()["test_command"]
        test_command = list(configured) if isinstance(configured, list) else None
    executor = Executor(store)
    result = executor.apply(
        args.component,
        target,
        approval=approval,
        approved_major=bool(args.approve_major),
        project_root=Path(args.project_root) if args.project_root else None,
        test_command=test_command,
        dry_run=not args.execute,
    )
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    return 0 if result.get("status") in ("planned", "succeeded") else 1


def _cmd_report(args: argparse.Namespace) -> int:
    store = get_store(args.workspace)
    print(render_report(build_report(store), args.format), end="")
    return 0


def _cmd_acknowledge(args: argparse.Namespace) -> int:
    store = get_store(args.workspace)
    with store.locked_state() as state:
        count = acknowledge_findings(
            state, component_id=args.component, finding_key=args.finding_id, all_unacknowledged=bool(args.all)
        )
    print(f"Acknowledged {count} finding(s).")
    return 0


def _cmd_backup(args: argparse.Namespace) -> int:
    store = get_store(args.workspace)
    manifest = store.backup(Path(args.destination))
    print(f"Backup written to {Path(args.destination)} ({len(manifest.get('files', {}))} files).")
    return 0


def _cmd_session_start(args: argparse.Namespace) -> int:
    store = get_store(args.workspace)
    outcome = _session_start(store, args.harness, offline=args.offline)
    print(harness_mod.format_harness_output(args.harness, args.format or "plain", outcome["lines"]))
    return 0


def _cmd_observe(args: argparse.Namespace) -> int:
    store = get_store(args.workspace)
    payload = _read_payload(args.payload)
    observation = harness_mod.extract_observation(payload, harness=args.harness, tool_override=args.tool)
    from datetime import datetime

    config = validate_config(store.load_config())
    now = datetime.now().astimezone()
    with store.locked_state() as state:
        harness_mod.record_observation(state, observation)
    state_after = store.load_state()
    due = due_windows(now, config, state_after)
    check_ran = False
    if due or state_after.get("last_check") is None:
        _session_start(store, args.harness, offline=args.offline)
        check_ran = True
    if args.format in ("gemini", "cursor"):
        lines = notify_lines(store.load_state()) if check_ran else []
        print(harness_mod.format_harness_output(args.harness, args.format, lines) if lines else "{}")
    return 0


def _cmd_config(args: argparse.Namespace) -> int:
    store = get_store(args.workspace)
    config = store.load_config()
    if args.windows or args.timezone:
        if args.windows:
            config["windows"] = [item.strip() for item in args.windows.split(",")]
        if args.timezone:
            config["timezone"] = args.timezone
        config = validate_config(config)
        store.save_config(config)
    _print_json(config)
    return 0


def _cmd_harness(args: argparse.Namespace) -> int:
    if args.harness_action == "list":
        if args.format == "json":
            _print_json(harness_mod.CAPABILITIES)
        else:
            for name in harness_mod.HARNESSES:
                cap = harness_mod.CAPABILITIES[name]
                print(
                    f"{name}: status={cap['status']} tested={cap.get('tested_version')} install={cap.get('install_scope')}"
                )
        return 0
    project = Path(args.project or ".")
    if args.harness_action == "install":
        result = harness_mod.install_adapter(
            args.harness_name, project, dry_run=bool(args.dry_run), python_cmd=args.python_cmd
        )
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    result = harness_mod.uninstall_adapter(args.harness_name, project, dry_run=bool(args.dry_run))
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="update", description="Cross-harness local software update tracking. Read-only by default."
    )
    parser.add_argument(
        "--workspace", default=None, help="private local workspace (default: UPDATE_WORKSPACE or ~/.update/workspace)"
    )
    parser.add_argument("--version", action="version", version=f"update {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name: str, builder: Callable[[argparse.ArgumentParser], None]) -> None:
        child = sub.add_parser(name)
        builder(child)
        return None

    add("init", lambda p: None)
    p_doctor = sub.add_parser("doctor")
    p_doctor.add_argument("--format", choices=("text", "json"), default="text")

    p_scan = sub.add_parser("scan")
    p_scan.add_argument(
        "--root", action="append", default=[], help="directory to scan for git repositories (repeatable)"
    )
    p_scan.add_argument("--no-repos", action="store_true")

    p_register = sub.add_parser("register")
    p_register.add_argument("--ecosystem", required=True)
    p_register.add_argument("--name", required=True)
    p_register.add_argument("--version", default=None)
    p_register.add_argument("--kind", default="explicit")
    p_register.add_argument("--confidence", choices=("verified", "inferred", "unknown"), default="inferred")
    p_register.add_argument("--source-kind", default=None)
    p_register.add_argument("--source-id", default=None)

    p_import = sub.add_parser("import-inventory")
    p_import.add_argument("file")

    p_releases = sub.add_parser("releases")
    p_releases.add_argument("--component", default=None)
    p_releases.add_argument("--offline", action="store_true")

    p_deps = sub.add_parser("deps")
    p_deps.add_argument("path")
    p_deps.add_argument("--format", choices=("text", "json"), default="text")
    p_deps.add_argument("--no-store", action="store_true")

    p_check = sub.add_parser("check")
    p_check.add_argument("--offline", action="store_true")
    p_check.add_argument("--scan", action="store_true")
    p_check.add_argument("--root", action="append", default=[])
    p_check.add_argument("--no-repos", action="store_true")
    p_check.add_argument("--project", action="append", default=[])

    p_plan = sub.add_parser("plan")
    p_plan.add_argument("--project", action="append", default=[])

    p_update = sub.add_parser("update")
    p_update.add_argument("component")
    p_update.add_argument("--version", default=None)
    p_update.add_argument("--approve", action="store_true")
    p_update.add_argument("--approve-major", action="store_true")
    p_update.add_argument("--background", action="store_true")
    p_update.add_argument(
        "--execute", action="store_true", help="actually run the package manager (default is dry-run plan)"
    )
    p_update.add_argument("--project-root", default=None)
    p_update.add_argument(
        "--test-command", default=None, help='JSON list argv for post-update tests, e.g. \'["npm","test"]\''
    )

    p_report = sub.add_parser("report")
    p_report.add_argument("--format", choices=("text", "markdown", "md", "json"), default="text")

    p_ack = sub.add_parser("acknowledge")
    p_ack.add_argument("component", nargs="?", default=None)
    p_ack.add_argument("--finding-id", default=None)
    p_ack.add_argument("--all", action="store_true")

    p_backup = sub.add_parser("backup")
    p_backup.add_argument("destination")

    p_session = sub.add_parser("session-start")
    p_session.add_argument("--harness", required=True, choices=list(harness_mod.HARNESSES))
    p_session.add_argument("--offline", action="store_true")
    p_session.add_argument("--format", choices=("plain", "gemini", "cursor"), default="plain")

    p_observe = sub.add_parser("observe")
    p_observe.add_argument("--harness", required=True, choices=list(harness_mod.HARNESSES))
    p_observe.add_argument("--tool", default=None)
    p_observe.add_argument("--payload", default=None)
    p_observe.add_argument("--offline", action="store_true")
    p_observe.add_argument("--format", choices=("plain", "gemini", "cursor"), default="plain")

    p_config = sub.add_parser("config")
    p_config.add_argument("--windows", default=None, help='three HH:MM values, e.g. "09:00,13:00,18:00"')
    p_config.add_argument("--timezone", default=None)

    p_harness = sub.add_parser("harness")
    harness_sub = p_harness.add_subparsers(dest="harness_action", required=True)
    p_harness_list = harness_sub.add_parser("list")
    p_harness_list.add_argument("--format", choices=("text", "json"), default="text")
    p_harness_install = harness_sub.add_parser("install")
    p_harness_install.add_argument("harness_name", choices=list(harness_mod.HARNESSES))
    p_harness_install.add_argument("--project", default=".")
    p_harness_install.add_argument("--dry-run", action="store_true")
    p_harness_install.add_argument("--python-cmd", default="python")
    p_harness_uninstall = harness_sub.add_parser("uninstall")
    p_harness_uninstall.add_argument("harness_name", choices=list(harness_mod.HARNESSES))
    p_harness_uninstall.add_argument("--project", default=".")
    p_harness_uninstall.add_argument("--dry-run", action="store_true")
    _ = (
        p_doctor,
        p_scan,
        p_register,
        p_import,
        p_releases,
        p_deps,
        p_check,
        p_plan,
        p_update,
        p_report,
        p_ack,
        p_backup,
        p_session,
        p_observe,
        p_config,
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "format", None) in ("md",) and args.command == "report":
        args.format = "markdown"
    handlers: dict[str, Callable[[argparse.Namespace], int]] = {
        "init": _cmd_init,
        "doctor": _cmd_doctor,
        "scan": _cmd_scan,
        "register": _cmd_register,
        "import-inventory": _cmd_import,
        "releases": _cmd_releases,
        "deps": _cmd_deps,
        "check": _cmd_check,
        "plan": _cmd_plan,
        "update": _cmd_update,
        "report": _cmd_report,
        "acknowledge": _cmd_acknowledge,
        "backup": _cmd_backup,
        "session-start": _cmd_session_start,
        "observe": _cmd_observe,
        "config": _cmd_config,
        "harness": _cmd_harness,
    }
    handler = handlers.get(str(args.command))
    if handler is None:
        parser.print_help()
        return 2
    try:
        return handler(args)
    except (ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
