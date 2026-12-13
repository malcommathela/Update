# Update

Cross-harness, local-first maintenance tracking: discover software, verify upstream releases, evaluate, ask, then update and verify. Real inventory lives in a private local workspace outside this repo.

## Where things live

| Folder | What it holds |
|---|---|
| `update/` | harness-neutral core CLI (`python -m update`); thin adapters in `update/harness.py` |
| `stages/` | the maintenance pipeline contracts, in execution order |
| `_shared/` | factory: architecture, upstream pin, decisions |
| `_templates/` | blank record starters and the local-workspace contract |
| `_tools/` | `links.py` link check, `index.py` map index generator |
| `map/` | System Map: object/process cards and change-impact index |
| `tests/` | unit, integration, security and end-to-end suites |
| `docs/` | harness matrix, security review |

## Route by task

| If | Go to | Then stop at |
|---|---|---|
| starting a maintenance check | [01_discover](stages/01_discover/CONTEXT.md) | each stage check |
| adding a release source | [04_release-intel](stages/04_release-intel/CONTEXT.md) | adapter fixtures pass |
| changing a harness adapter | [05_harness](stages/05_harness/CONTEXT.md) | capability tests pass |
| executing an update | [06_evaluate-execute](stages/06_evaluate-execute/CONTEXT.md) | approval + verification |
| asked for status | `update report` or [07_verify-report](stages/07_verify-report/CONTEXT.md) | report what exists on disk |
| understanding code layout | [map](map/AGENTS.md) | one hop to the card |

## Non-negotiable rules

- Discovery is read-only. Never modify software or project dependencies without explicit approval.
- Real developer inventory stays outside this repository (`UPDATE_WORKSPACE`, default `~/.update/workspace`).
- A release never implies an installation; inventory changes only after verified observation.
- Maintenance history is append-only; corrections are new events.
- No daemon, cloud service, database or custom agent runtime. Checks run in active sessions only.
- Nothing moves to the next stage until the last one's check passes.
