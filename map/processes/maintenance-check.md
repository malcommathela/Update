---
type: process
status: verified
consumes: [../objects/core/discovery.md, ../objects/core/dependencies.md, ../objects/core/releases.md, ../objects/core/store.md]
produces: [../objects/core/notify.md, ../objects/core/evaluate-execute.md]
---

# maintenance-check

One check turns stored observations into stored releases, findings and a maintenance event, without installing anything.

## Input -> Movement -> Output

Input is the local inventory plus optional fresh discovery and project paths. Movement fetches authoritative releases per component, attaches OSV advisories, analyses projects, evaluates candidates against pins and ranges, and persists deduped findings. Output is updated Release History, findings in state, dependency upserts, and one check maintenance event (partial when any source failed).

## Why this shape

Separating fetch, evaluate and persist lets failures stay visible per component while successful parts still land, and makes offline runs a pure re-evaluation of stored data.

## Steps

1. Optionally upsert discovered records and dependency nodes: `update/cli.py:104`.
2. Fetch releases per tracked component; a failed component records a failure and keeps prior history: `update/releases.py` fetch_component_releases.
3. Evaluate and persist findings, then append the check event: `update/cli.py:104` run_check_pipeline body.

## If you change this

- **Hits:** session-start summaries, report contents, maintenance history volume
- **Does not hit:** record schemas, hook file formats

## Surfaces

| Surface | Role |
|---|---|
| CLI check/session-start | runs |
| local workspace | writes |

## See

- Objects: `../objects/adapters/cli.md`
- Source: `update/cli.py`
