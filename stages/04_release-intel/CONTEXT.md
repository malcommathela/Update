# 04_release-intel - fetch authoritative upstream releases

One job: store each distinct upstream release once, with evidence, independent of installation state.

## Inputs
- Working (this run): `$UPDATE_WORKSPACE/records/releases.json`
- Reference (every run): `../../_templates/release-record.json`
- Reference (every run): `../../_shared/architecture.md`

Do NOT load: inventory versions as release evidence; registries and GitHub are distinct sources.

## Process
1. Run `python -m update releases` or `python -m update check`.
2. Adapters cover GitHub Releases/tags, npm, PyPI, crates.io and the Go proxy; advisories come from OSV only.
3. Rate-limit, offline and source failures keep previously stored history intact and are reported per component.

## Outputs
- release records -> `$UPDATE_WORKSPACE/records/releases.json`

## Check
`python -m unittest tests.test_releases` passes, including pagination, yanked versions and idempotent re-discovery.
