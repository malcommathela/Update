# 02_records - persist the three canonical records

One job: keep Inventory, Release History and Maintenance History truthful and durable outside this repo.

## Inputs
- Working (this run): `$UPDATE_WORKSPACE/records/inventory.json`
- Working (this run): `$UPDATE_WORKSPACE/records/releases.json`
- Working (this run): `$UPDATE_WORKSPACE/records/maintenance.jsonl`
- Reference (every run): `../../_shared/decisions/002-json-canonical-records.md`
- Reference (every run): `../../_templates/maintenance-record.json`

Do NOT load: generated catalogs as a source of truth; they are derived.

## Process
1. Validate every record against `update/records.py` before writing.
2. Write atomically under the workspace lock; dedupe releases; append maintenance events only.
3. On corruption, preserve a `*.corrupt-*` copy and stop; never overwrite history to fix it.

## Outputs
- canonical records and generated catalogs -> `$UPDATE_WORKSPACE`

## Check
`python -m unittest tests.test_records_store` passes, including concurrency, dedup and corruption cases.
