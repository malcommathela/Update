# 01_discover - observe installed software and repositories

One job: discover what exists with provenance, changing nothing on the machine.

## Inputs
- Working (this run): `$UPDATE_WORKSPACE/records/inventory.json`
- Reference (every run): `../../_shared/architecture.md`
- Reference (every run): `../../_templates/inventory-record.json`

Do NOT load: release history, other stages' contracts, or the whole local workspace.

## Process
1. Sessions discover automatically: the first session and each due window run discovery before the check. Run `python -m update scan` manually only for debugging (add `--root DIR` to also scan git repositories).
2. Parsers read package-manager metadata only; commands are argv lists with secret env scrubbed.
3. Anything not discoverable reliably enters by explicit `register` or `import-inventory`, at `inferred` confidence.

## Outputs
- inventory upserts -> `$UPDATE_WORKSPACE/records/inventory.json`

## Check
`python -m unittest tests.test_discovery` passes; an encountered repository or command never appears as installed software without evidence.
