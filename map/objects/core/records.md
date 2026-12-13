---
type: object
cluster: core
universe: live
status: verified
entity: update/records.py
---

# Records

The three canonical record shapes: Software Inventory, Release History, Maintenance History, plus stable ids and redaction. Lives in the private local workspace at runtime; only templates ship here.

## Why this shape

One validated shape per record is what makes inventory, releases and history queryable instead of three piles of JSON. A release can never imply an installation because the shapes are separate.

## Shape

- `make_inventory` / `validate_inventory`: stable id `{ecosystem}:{slug}`, kind, confidence, tracking state, evidence, timestamps.
- `make_release` / `validate_release`: dedup key `(source_kind, source_id, version, channel)`, yanked/prerelease flags, published/discovered times.
- `make_maintenance` / `validate_maintenance`: append-only event with outcome enum, approval, tests, verification, rollback.
- `redact`: secret-like keys become `[redacted]`; URL credentials stripped everywhere including free text.

Citations: `update/records.py:197` make_inventory area, `update/records.py:236` make_release area, `update/records.py:275` make_maintenance area

## Connected to

- **owns:** record schemas and id rules
- **owned-by:** store (persists), discovery/releases/deps/execute (produce)
- **joins:** templates in `_templates/`
- **looks-like-but-is-not:** not storage; it performs no IO

## If you change this

- **Hits:** store validation, every producer, templates, report output
- **Does not hit:** version comparison, harness hook files

## Surfaces

| Surface | Role |
|---|---|
| store | reads/writes validated records |
| discovery, releases, deps, execute | writes via constructors |

## See

- Source: `update/records.py`
- Templates: `_templates/inventory-record.json`, `_templates/release-record.json`, `_templates/maintenance-record.json`
