# 03_dependencies - graph project dependencies read-only

One job: turn manifests and lockfiles into dependency nodes linked to upstream identities.

## Inputs
- Working (this run): `$UPDATE_WORKSPACE/records/inventory.json`
- Reference (every run): `../../_shared/architecture.md`

Do NOT load: the project's source files; analysis reads manifest/lockfile text only.

## Process
1. Run `python -m update deps <project>`; it never writes to the project.
2. Declared ranges and resolved versions stay separate; mismatches are reported, not repaired.
3. Unsupported formats (currently `pnpm-lock.yaml`) are named explicitly.

## Outputs
- dependency inventory upserts -> `$UPDATE_WORKSPACE/records/inventory.json`
- analysis -> stdout / `--format json`

## Check
`python -m unittest tests.test_deps` passes; project files are byte-identical after analysis.
