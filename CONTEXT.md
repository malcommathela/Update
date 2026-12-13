# Update - pipeline and record schema

One job: keep a developer's software inventory, upstream release history and maintenance history truthful, then propose and (only with approval) apply verified updates.

## Inputs
- Reference (every run): `_shared/architecture.md`
- Reference (every run): `_shared/upstream.md`
- Reference (every run): `_templates/inventory-record.json`
- Reference (every run): `_templates/release-record.json`
- Reference (every run): `_templates/maintenance-record.json`

Do NOT load: the map cards, other stages' contracts, or any real local workspace while working in this product repository.

## Forms used

- **Pipeline** (`stages/01_...` to `07_...`): one maintenance run, checks between stages.
- **Record library** (instantiated in the private local workspace): three shelves - Software Inventory, Release History, Maintenance History - each copied from `_templates/`. The product repo holds only schemas and fake examples.
- **System map** (`map/`): nouns, verbs and change impacts for later agents editing this code.

## The three canonical records

1. **Software Inventory** (`records/inventory.json` in the local workspace): installed tools, repositories, projects, environments, containers and dependencies. Stable id `{ecosystem}:{slug}`, observed version, confidence (`verified`/`inferred`/`unknown`), evidence, tracking state.
2. **Release History** (`records/releases.json`): deduped upstream releases by `(source_kind, source_id, version, channel)`. Independent of installation; registry and GitHub identities are never conflated.
3. **Maintenance History** (`records/maintenance.jsonl`): append-only events for every check, plan, denial, attempt, test result, verification and rollback.

## Process

1. `update scan` discovers; `update check` fetches releases, evaluates, persists findings and appends a check event.
2. `update plan` shows recommendations only. `update update <component>` is a dry-run plan unless `--execute --approve` (and `--approve-major` for majors) are given.
3. Session hooks call `update session-start`; due windows run the same pipeline. No session, no check.

## Outputs

- Local workspace records, catalogs and findings (never committed here).
- This repo: code, schemas, templates, contracts, docs, tests.

## Check

Run `python -m unittest discover -s tests` and `python _tools/links.py`; both must pass.

## Unresolved questions

- Codex/Gemini/Copilot binary behavior is contract-documented but not binary-tested (binaries absent at implementation time). See `docs/harness-matrix.md`.
- `pnpm-lock.yaml` parsing is unsupported; declared ranges still come from `package.json`.
