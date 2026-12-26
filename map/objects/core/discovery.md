---
type: object
cluster: core
universe: live
status: verified
entity: update/discovery.py
---

# Discovery

Read-only observation of installed software and repositories: pure parsers for each package-manager output plus argv runners with scrubbed environment.

## Why this shape

Provenance beats guesses: each record carries its method and confidence, and unsupported sources are reported instead of silently skipped. Parsers are pure functions so fixtures test them without a real machine.

## Shape

- Parsers: npm/pnpm JSON, pip/uv JSON, Poetry text, `cargo install --list`, Homebrew, dpkg, `go version -m`, Docker ps lines, yarn global dir, WinGet export JSON (`winget export --include-versions` to a temp file), Scoop export JSON (`scoop export`).
- `discover_installed`: only runs managers present on PATH; failures and unsupported sources are returned, not raised.
- `discover_repositories`: finds `.git` roots, records remote (credential-stripped), commit, branch, dirty flag.
- `register_component`: explicit registration path at `inferred` confidence.

Citations: `update/discovery.py:44` run_argv, `update/discovery.py:382` discover_installed, `update/discovery.py:528` discover_repositories

## Connected to

- **owns:** observation methods and confidence assignment
- **owned-by:** CLI scan/check
- **joins:** records (make_inventory), store (upsert)
- **looks-like-but-is-not:** not per-project dependency analysis; that is deps

## If you change this

- **Hits:** inventory evidence/confidence semantics, e2e fixtures
- **Does not hit:** releases, schedule, evaluate

## Surfaces

| Surface | Role |
|---|---|
| package managers on PATH | reads metadata only |
| store | writes inventory upserts |

## See

- Source: `update/discovery.py`
