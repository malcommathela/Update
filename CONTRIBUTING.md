# Contributing to Update

Thanks for considering a contribution. Update is a local-first, cross-harness maintenance tracker: it discovers installed software, verifies upstream releases, explains what is outdated, and only applies updates after explicit approval. The core CLI in `update/` is Python standard library only (Python >= 3.11) — no daemon, no cloud service, no database, no custom agent runtime.

## Setup

```bash
pip install .
pip install ruff mypy
python -m update init
python -m update doctor
```

## Run the checks before opening a pull request

CI runs exactly these on Python 3.11, 3.12 and 3.13 (see [.github/workflows/ci.yml](.github/workflows/ci.yml)):

```bash
ruff check update tests _tools
ruff format --check update tests _tools
mypy update
python -m unittest discover -s tests
python _tools/links.py
```

If `ruff format --check` fails, run `ruff format update tests _tools` and commit the result.

## Understand the layout first

| Folder | What it holds |
|---|---|
| `update/` | Harness-neutral core CLI; thin adapters in `update/harness.py` |
| `stages/` | Maintenance pipeline contracts, in execution order (`01_discover` to `07_verify-report`) |
| `_shared/` | Architecture, upstream pin, decision records |
| `_templates/` | Blank record starters and the local-workspace contract |
| `_tools/` | `links.py` link check, `index.py` map index generator |
| `map/` | System Map: object/process cards and change-impact index |
| `tests/` | Unit, integration, security and end-to-end suites |
| `docs/` | Harness matrix and security review |

Start from the routing table in [AGENTS.md](AGENTS.md), then follow one hop to the relevant card in [map/AGENTS.md](map/AGENTS.md).

## Non-negotiable rules

These come from [AGENTS.md](AGENTS.md) and are not up for negotiation in a pull request:

- Discovery is read-only. Never modify installed software or project dependencies without explicit approval.
- Real developer inventory stays outside this repository (`UPDATE_WORKSPACE`, default `~/.update/workspace`). Never commit a real workspace, inventory, or credentials.
- A release never implies an installation; inventory changes only after verified observation.
- Maintenance history is append-only; corrections are new events.
- Checks run in active sessions only. Nothing moves to the next stage until the last one's check passes.

## Code style

- Standard library only in the core (`dependencies` is empty in `pyproject.toml`). Adding a dependency needs a justification in the pull request description.
- `ruff` with line-length 120 and target `py311`; `mypy` in strict mode must pass.
- No comments in code — write names and structure so the code documents itself.
- Follow the surrounding patterns: argv lists only for subprocesses, secret-bearing environment variables scrubbed, secret-like record keys redacted. See [docs/security-review.md](docs/security-review.md).

## Tests

- Before writing a new test, check whether an existing suite in `tests/` already covers the same behavior; extend that suite or its parameterized cases instead of duplicating coverage.
- Add a regression test for every bug fix and a focused test for new non-trivial logic.
- Run the focused tests first, then the full suite: `python -m unittest discover -s tests`.

## Documentation and the System Map

- If your change alters behavior or structure, update the matching `map/` card and any affected docs in the same pull request. Generated indexes (`map/**/_index.md`, catalogs) are produced by `_tools/index.py` — do not edit them by hand.
- Keep [README.md](README.md) in sync for user-visible changes, and run `python _tools/links.py` so relative links keep resolving.

## Pull requests

1. Branch from `main` with a focused change — one concern per pull request.
2. Run all the checks above and make sure they pass.
3. In the pull request description, say what changed and why, how you verified it, and any risk or intentional behavior change.
4. Maintainer review before merge; CI must be green on all three Python versions.

## Security reports

Never commit secrets, tokens, or real inventory data. If you find a security problem, contact the maintainer privately through GitHub instead of opening a public issue with exploit details.
