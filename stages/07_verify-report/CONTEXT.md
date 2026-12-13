# 07_verify-report - verify outcomes and report state

One job: show what is discovered, recommended, approved, attempted, verified or blocked - from disk, not memory.

## Inputs
- Working (this run): `$UPDATE_WORKSPACE/records/inventory.json`
- Working (this run): `$UPDATE_WORKSPACE/records/maintenance.jsonl`
- Reference (every run): `../../docs/security-review.md`

Do NOT load: the whole workspace; start from `catalogs/` and the report.

## Process
1. Run `python -m update report` (`--format markdown|json` available).
2. Unacknowledged findings persist in state and surface on the next session start until `update acknowledge`.
3. Walk the workspace cold: root `AGENTS.md` plus at most two reads must answer where things live.

## Outputs
- report -> stdout
- findings -> `$UPDATE_WORKSPACE/state/state.json`

## Check
`python -m unittest discover -s tests` and `python _tools/links.py` pass; `tests/test_e2e.py` covers discover to verified history end to end.
