<p align="center">
  <img src="assets/logo.png" alt="Update logo" width="240">
</p>

# Update

Cross-harness, local-first software maintenance tracking for a developer machine. Update discovers what you have installed, checks authoritative upstream releases, explains what is outdated and why, and - only when you explicitly approve - applies updates through your existing package managers, verifies the result, and records everything.

No daemon, no cloud service, no database, no custom agent runtime. Checks run inside active agent sessions (OpenCode, Claude Code, Codex, Gemini CLI, GitHub Copilot, Cursor) during three configurable daily windows. Discovery is read-only by default. Your real inventory lives in a private local workspace outside this repository.

## Install

```bash
pip install .
```

Requires Python >= 3.11. The core uses only the standard library.

## Quick start — automatic after a one-time harness install

```bash
python -m update harness install opencode --project .   # or claude/codex/gemini/copilot/cursor
```

Then restart your harness and just use it. No scan/check/plan commands to remember:

- **First session** automatically discovers installed software and runs a first check immediately.
- **After that**, each due daily window (default 09:00, 13:00, 18:00) re-discovers and re-checks inside active sessions, and findings are surfaced in session context.
- The only step that stays yours is **approval**: when your agent presents a recommended update, approving in chat is enough — the agent runs the approval-gated update and verification for you. Major versions are presented separately.

Manual commands (`scan`, `check`, `plan`, `report`, `update`, …) remain available for debugging, scripting, and one-off checks; run `python -m update doctor` if anything looks wrong. Project dependency graphs (`update deps <path>`, `update check --project <path>`) are analyzed on demand when you work in that project.

## How it works

1. **Discovery** (automatic in sessions; `update scan` manually): parses npm/pnpm/yarn global installs, pip/uv lists, Poetry project output, `cargo install --list`, Go binary build info, Homebrew, dpkg, Docker containers, Python/Node environments and git repositories under given roots. Anything unreliable enters via `update register` / `update import-inventory` with explicit `inferred` confidence.
2. **Release intelligence** (`update check`/`releases`): GitHub Releases/tags, npm registry, PyPI, crates.io and the Go module proxy are fetched and stored once in Release History. OSV advisories are attached only when authoritative. Offline and rate-limited runs keep prior history.
3. **Dependency analysis** (`update deps`): npm manifests + `package-lock.json`/`yarn.lock`, Python `pyproject.toml`/`requirements.txt` + `uv.lock`/`poetry.lock`/`Pipfile.lock`, Cargo + `Cargo.lock`, Go `go.mod`. Declared ranges and resolved versions stay separate; mismatches are reported. Project files are never modified.
4. **Scheduling**: the first session after install discovers and checks immediately. After that, three windows per day (default 09:00, 13:00, 18:00 in your local timezone, configurable via `update config`) each re-discover and re-check once; during long sessions, tool observations re-check whether a window became due. No active session means no check - `AGENTS.md` cannot wake an inactive harness.
5. **Evaluation**: verifies observed versions against stored releases, advisories, pins and lockfile ranges; classifies patch/minor/major risk. Never picks the lexical maximum version. Project constraints (exact pins, declared ranges, direct vs transitive) are enforced from the manifest analysis and from stored dependency evidence in every run — pinned and out-of-range candidates are blocked, and transitive dependencies are informational only.
6. **Safe execution**: dry-run by default. Applying requires `--approve` (and `--approve-major` for majors), refuses dirty git worktrees, uses a reversible branch for project updates, verifies the actually installed version afterwards, optionally runs your configured test command, and appends a Maintenance History event for every outcome. Inventory changes only after verification.
7. **Reporting**: deduplicated findings persist until acknowledged and surface at the next session start. `update report` shows discovered, recommended, approved, attempted, verified and blocked states, plus any interrupted updates (a `started` event with no terminal outcome, e.g. after a crash mid-apply) so you can reconcile with the package manager before retrying. Discovery failures during a check are recorded on the check event instead of being silently dropped.

## Local workspace

`update init` creates a private workspace (default `~/.update/workspace`, override with `--workspace` or `UPDATE_WORKSPACE`) containing:

- `records/inventory.json` - Software Inventory
- `records/releases.json` - Release History
- `records/maintenance.jsonl` - append-only Maintenance History
- `state/state.json`, `state/config.json` - windows, findings, settings
- `catalogs/` - generated indexes (do not edit by hand)

The store refuses to place the workspace inside a clone of this repo (override with `UPDATE_ALLOW_INREPO=1` for tests). Back up with `python -m update backup <dir>`, which writes a manifest with SHA-256 hashes. If a JSON file is ever corrupt, a `*.corrupt-*` copy is preserved and the error is reported instead of silently overwriting data.

## Harness integration

```bash
python -m update harness install opencode --project .
python -m update harness install claude --project .
python -m update harness list
python -m update harness uninstall claude --project .
```

See [docs/harness-matrix.md](docs/harness-matrix.md) for per-harness capabilities, tested versions and limitations. OpenCode and Claude Code adapters are contract-tested; Codex, Gemini, Copilot and Cursor adapters are generated from official docs and marked experimental until binary-tested.

## Supported ecosystems

| Area | Supported | Notes |
|---|---|---|
| Installed discovery | npm, pnpm, yarn global dir, pip, uv, cargo install, Go binaries (`go version -m`), Homebrew, dpkg, Docker, WinGet (export JSON), Scoop (export JSON), git repositories | Poetry has no machine-global list; unsupported sources are reported, never guessed |
| Release sources | GitHub Releases + tags, npm registry, PyPI, crates.io, Go proxy, winget-pkgs version directories, Scoop bucket manifests (GitHub-hosted buckets), OSV advisories | Credentials: none required; GitHub unauthenticated rate limits apply (failures are reported, history preserved) |
| Windows package managers | WinGet and Scoop installed discovery, candidate resolution, version-specific approved updates, re-export verification | WinGet candidates resolve only for packages from the `winget` source (via microsoft/winget-pkgs, applied with `--source winget`); other sources (e.g. msstore) are discovery-only. Scoop candidates resolve only for GitHub-hosted buckets; custom/non-GitHub buckets are discovery-only. Scoop global scope is preserved (`--global`). Inventory advances only when the post-update export shows the target version from the same source/bucket/scope |
| Project deps | npm (incl. workspaces), Python (pyproject/requirements/uv.lock/poetry.lock/Pipfile.lock), Cargo (incl. workspace members), Go modules | `pnpm-lock.yaml` resolution is unsupported; declared ranges are still reported |

## Commands

`init`, `doctor`, `scan`, `register`, `import-inventory`, `releases`, `deps`, `check`, `plan`, `update`, `report`, `acknowledge`, `backup`, `session-start`, `observe`, `config`, `harness list|install|uninstall`. Run `python -m update <command> --help`.

## Development

```bash
python -m unittest discover -s tests
python _tools/links.py
ruff check update tests _tools
ruff format --check update tests _tools
mypy update
```

Architecture, ICM contracts and the System Map live in [CONTEXT.md](CONTEXT.md), [_shared/architecture.md](_shared/architecture.md) and [map/AGENTS.md](map/AGENTS.md). Security review: [docs/security-review.md](docs/security-review.md).

## Limitations

- Checks happen only during active sessions unless you separately enable a supported background integration (none is required or bundled).
- Discovery cannot be complete for every machine; uncertain attribution is labelled `inferred`/`unknown`.
- Advisory data comes from OSV; absence of data is reported as unknown, never as "safe".
- Updates always go through your existing package managers; the tool invents no install mechanism of its own.
- WinGet packages not from the `winget` source and Scoop apps from non-GitHub buckets are discovered but have no authoritative candidate source — they are reported as unsupported for checking/updating, never guessed.
