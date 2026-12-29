---
type: object
cluster: adapters
universe: live
status: verified
entity: update/cli.py
---

# CLI

The single entry point (`python -m update`, `update` script): argparse commands wiring discovery, releases, deps, schedule, evaluation, execution, notify and harness adapters, plus the check pipeline used by sessions.

## Why this shape

Every harness and every human runs the same commands, so behavior cannot drift between entry points. `run_check_pipeline` is shared by `check`, `session-start` and `observe`.

## Shape

- Commands: init, doctor, scan, register, import-inventory, releases, deps, check, plan, update, report, acknowledge, backup, session-start, observe, config, harness.
- `run_check_pipeline`: optional discovery upserts (with discovery failures recorded on the check event), optional project analyses, per-component release fetch with failure capture, OSV advisories, evaluate with fresh-analysis constraints merged over stored dependency-evidence constraints (pins, declared ranges, direct/transitive), persist findings, append check maintenance event.
- Exit codes: 0 ok, 1 update failed/denied or deps errors, 2 usage/source/partial failures (session hooks never fail the harness session).

Citations: `update/cli.py:139` run_check_pipeline, `update/cli.py:302` _session_start, `update/cli.py:728` build_parser, `update/cli.py:858` main

## Connected to

- **owns:** command surface and pipeline wiring
- **owned-by:** `__main__` and installed `update` script
- **joins:** every core module
- **looks-like-but-is-not:** not business logic; each command delegates to its module

## If you change this

- **Hits:** installed harness hooks (they call command names), README, harness matrix
- **Does not hit:** record schemas unless outputs change

## Surfaces

| Surface | Role |
|---|---|
| terminal / harness hooks | reads argv, writes stdout |
| local workspace | reads/writes via store |

## See

- Source: `update/cli.py`
