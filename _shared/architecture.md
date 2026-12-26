# Architecture

Update is a harness-neutral Python core (standard library only) plus thin per-harness adapters. One agent in any harness runs the same CLI; folder structure, not a runtime, is the orchestration (ICM).

```mermaid
flowchart LR
  H[harness session<br/>OpenCode / Claude / Codex /<br/>Gemini / Copilot / Cursor] -->|session-start / observe| A[harness adapters<br/>update/harness.py]
  A --> C[core CLI<br/>update/cli.py]
  C --> D[discovery<br/>update/discovery.py]
  C --> R[release intelligence<br/>update/releases.py]
  C --> P[project deps<br/>update/deps.py]
  C --> S[schedule<br/>update/schedule.py]
  C --> E[evaluate + execute<br/>update/evaluate.py, update/execute.py]
  C --> N[notify / report<br/>update/notify.py]
  D --> V[versions<br/>update/versions.py]
  R --> V
  P --> V
  E --> V
  C --> T[store<br/>update/store.py]
  T --> W[(private local workspace<br/>outside this repo)]
```

## Responsibilities

| Component | File | Job |
|---|---|---|
| Versions | `update/versions.py` | Preserve original strings; normalized compare; SemVer/prerelease rules; range `satisfies()` |
| Records | `update/records.py` | The three canonical record shapes, stable ids, validation, secret redaction |
| Store | `update/store.py` | Private local workspace IO: atomic writes, file lock, dedup, append-only maintenance, backup, catalogs |
| Discovery | `update/discovery.py` | Read-only parsers and argv runners for npm/pnpm/yarn/pip/uv/cargo/go/brew/dpkg/docker/winget/scoop/git + explicit registration |
| Releases | `update/releases.py` | Authoritative adapters: GitHub Releases/tags, npm, PyPI, crates.io, Go proxy, winget-pkgs, Scoop bucket manifests; OSV advisories; offline/rate-limit handling |
| Dependencies | `update/deps.py` | Manifest/lockfile graphs for npm, Python, Cargo, Go; mismatch reporting; never writes |
| Schedule | `update/schedule.py` | Three daily windows per local timezone, DST-safe due logic, backoff, session lock |
| Evaluate | `update/evaluate.py` | Candidate selection and risk classification against pins/ranges/lockfiles; never lexical-max |
| Execute | `update/execute.py` | Approval-gated apply via existing package managers; dirty-worktree block; verify; tests hook; maintenance events |
| Notify | `update/notify.py` | Deduped persistent findings, acknowledge, text/markdown/JSON reports |
| Harness | `update/harness.py` | Capability matrix and installable native adapters; session-start/observe contracts |
| CLI | `update/cli.py` | `python -m update ...` commands wiring the pipeline |

## Boundary

- Product repository (this repo): code, schemas in `_templates/`, fake demo fixtures only.
- Local workspace (`UPDATE_WORKSPACE` or `~/.update/workspace`): `records/inventory.json`, `records/releases.json`, `records/maintenance.jsonl`, `state/state.json`, `state/config.json`, generated `catalogs/`. The store refuses a workspace inside this repo unless `UPDATE_ALLOW_INREPO=1`.

## Invariants

- Release History never implies installation. Inventory version changes only on verified observation.
- History is append-only; corrections are new maintenance events.
- No shell execution of untrusted strings: argv lists only, secret-bearing env scrubbed.
- No checks while no harness session is active. Surfacing due checks happens on session start and on tool observation during long sessions.
