# Local maintenance workspace

One job: hold one developer's canonical maintenance records outside the product repository.

## Inputs
- Working (this run): `records/inventory.json`
- Working (this run): `records/releases.json`
- Working (this run): `records/maintenance.jsonl`

Do NOT load: the whole workspace for a status question; read `catalogs/` first.

## Process
1. Discovery writes inventory only from observed evidence.
2. Release fetching writes release history only; it never implies installation.
3. Every evaluation or update attempt appends one maintenance event.
4. Corrections are new maintenance events; canonical history is never rewritten.

## Outputs
- `records/inventory.json`, `records/releases.json`, `records/maintenance.jsonl` -> this folder

## Check
Run `update doctor` and confirm no `*.corrupt-*` file was produced by the last load.
