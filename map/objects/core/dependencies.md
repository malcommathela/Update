---
type: object
cluster: core
universe: live
status: verified
entity: update/deps.py
---

# Dependencies

Read-only project dependency graphs from manifests and lockfiles for npm, Python, Cargo and Go, with declared-vs-resolved mismatch reporting.

## Why this shape

Declared ranges and resolved versions answer different questions; conflating them hides exactly the drift a maintainer needs. Analysis must never rewrite the project it reads.

## Shape

- npm: `package.json` (dependencies/dev/optional/peer/overrides, workspaces, `npm:` aliases, git/local sources) merged with `package-lock.json` or `yarn.lock`.
- Python: `pyproject.toml` (PEP 508, optional groups, dependency-groups, Poetry sections), `requirements.txt` with includes/markers, resolved by `uv.lock`/`poetry.lock`/`Pipfile.lock` when present.
- Cargo: manifest tables incl. target/workspace deps, resolved by `Cargo.lock`.
- Go: `go.mod` requires incl. indirect flags and replace directives.
- Unsupported formats are listed in `unsupported` (today: `pnpm-lock.yaml` resolution).

Citations: `update/deps.py:63` parse_package_json, `update/deps.py:284` parse_pyproject, `update/deps.py:443` parse_cargo_toml, `update/deps.py:504` parse_go_mod, `update/deps.py:633` analyze_project

## Connected to

- **owns:** node shape (direct/scope/declared/resolved/source_kind)
- **owned-by:** CLI deps/check
- **joins:** versions (`satisfies`), records (component ids)
- **looks-like-but-is-not:** not discovery; no machine-global state

## If you change this

- **Hits:** constraints fed to evaluate, dependency inventory upserts
- **Does not hit:** schedule, harness, release fetching

## Surfaces

| Surface | Role |
|---|---|
| project manifests/lockfiles | reads only |
| store | writes dependency inventory when CLI asks |

## See

- Source: `update/deps.py`
