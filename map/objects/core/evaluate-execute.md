---
type: object
cluster: core
universe: live
status: verified
entity: update/evaluate.py
---

# Evaluate and execute

Evaluation picks a candidate from stored authoritative releases and classifies risk and blockers. Execution applies it only with explicit approval, through the existing package manager, then verifies before inventory changes.

## Why this shape

"Newest string wins" upgrades break machines, and silent strategy drift loses user work. Approval, dirty-worktree refusal, reversible branches and post-verification keep humans in charge of mutation while machines do the bookkeeping.

## Shape

- `evaluate_component`: stable-channel candidate newer than observed (prereleases only if already tracked or allowed), yanked excluded but reported, pins/ranges/advisories as blockers or reasons.
- `Executor.apply`: dry-run `planned` by default; denials recorded; major needs `approved_major`; background needs config opt-in; project updates require clean worktree and create `update/<name>-<version>` branch.
- Verification via package-manager listing; optional configured test command; partial outcomes never advance inventory.
- Every path appends Maintenance History events (`started`, `succeeded`, `failed`, `partial`, `denied`, `planned`).

Citations: `update/evaluate.py:59` evaluate_component, `update/evaluate.py:168` evaluate_all, `update/execute.py:26` build_apply_command, `update/execute.py:109` Executor class, `update/execute.py:136` apply method

## Connected to

- **owns:** recommendation and mutation policy
- **owned-by:** CLI plan/update/check
- **joins:** versions (bump/risk), releases (candidates), store (events + verified inventory)
- **looks-like-but-is-not:** not a package manager; it shells out to the user's own

## If you change this

- **Hits:** CLI plan/update output, maintenance history semantics, e2e expectations
- **Does not hit:** discovery, schedule, harness hook generation

## Surfaces

| Surface | Role |
|---|---|
| package managers | writes only after approval |
| maintenance.jsonl | appends every attempt |

## See

- Source: `update/evaluate.py`, `update/execute.py`
