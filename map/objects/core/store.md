---
type: object
cluster: core
universe: live
status: verified
entity: update/store.py
---

# Store

Private local workspace persistence: atomic JSON writes, cross-platform file lock, deduped releases, append-only maintenance, generated catalogs, backup. Refuses a workspace inside the product repo.

## Why this shape

Concurrent harness sessions must never silently lose records, and real inventory must never enter the product repository. Atomic replace plus one lock gives both.

## Shape

- Paths: `records/inventory.json`, `records/releases.json`, `records/maintenance.jsonl`, `state/state.json`, `state/config.json`, `catalogs/`.
- `upsert_inventory`: verified observations may change the version; weaker confidence never downgrades a verified version.
- `add_releases`: dedupes by release key, never deletes.
- `append_maintenance`: JSONL append with fsync.
- `_read_json`: corruption preserved as `*.corrupt-*` and raised, never overwritten.
- `backup`: copies canonical files plus a SHA-256 manifest outside the live workspace.

Citations: `update/store.py:57` Store class, `update/store.py:219` upsert_inventory area, `update/store.py:270` add_releases area

## Connected to

- **owns:** on-disk layout and write safety
- **owned-by:** CLI pipeline
- **joins:** records (schemas), schedule (config/state defaults)
- **looks-like-but-is-not:** not a database; catalogs it writes are derived, never canonical

## If you change this

- **Hits:** every command that persists, session-start state handling, backup users
- **Does not hit:** parsers and adapters that only read

## Surfaces

| Surface | Role |
|---|---|
| CLI pipeline | reads/writes |
| catalogs/ | writes generated only |

## See

- Source: `update/store.py`
