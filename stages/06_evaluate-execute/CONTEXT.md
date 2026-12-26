# 06_evaluate-execute - evaluate, ask, then apply safely

One job: turn verified inventory plus authoritative releases into a recommendation, and apply it only with explicit approval.

## Inputs
- Working (this run): `$UPDATE_WORKSPACE/records/inventory.json`
- Working (this run): `$UPDATE_WORKSPACE/records/releases.json`
- Working (this run): `$UPDATE_WORKSPACE/records/maintenance.jsonl`
- Reference (every run): `../../_shared/architecture.md`

Do NOT load: unstored or lexical version guesses; candidates come only from stored authoritative releases.

## Process
1. Run `python -m update plan` to see recommendations, risks, pins and blocked reasons.
2. Run `python -m update update <component>` for a dry-run plan. Applying needs `--execute --approve`, plus `--approve-major` for major changes. Pinned components, targets outside the declared range, and transitive dependencies are refused at the command and executor layers; edit the manifest (or update the direct dependency) instead.
3. Project updates refuse dirty worktrees and land on a reversible `update/<name>-<version>` branch.
4. Every outcome - planned, denied, failed, partial, succeeded - is appended to Maintenance History.

## Outputs
- maintenance events -> `$UPDATE_WORKSPACE/records/maintenance.jsonl`
- inventory version change only after post-update verification -> `$UPDATE_WORKSPACE/records/inventory.json`

## Check
`python -m unittest tests.test_evaluate_execute` passes for denied, approved, dirty, partial and failed paths.
