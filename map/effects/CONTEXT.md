# Effects - change-impact index

If you are changing X, open these cards first. This index never copies card content; if it disagrees with a card, fix the card.

| Changing | Open first | Does not hit |
|---|---|---|
| record shapes or ids (`update/records.py`) | `../objects/core/records.md`, `../objects/core/store.md` | harness adapters (they consume CLI output only) |
| store file layout or locking (`update/store.py`) | `../objects/core/store.md`, `../processes/maintenance-check.md` | release adapters |
| version comparison (`update/versions.py`) | `../objects/core/versions.md`, `../objects/core/evaluate-execute.md`, `../objects/core/dependencies.md` | store IO |
| discovery parsers (`update/discovery.py`) | `../objects/core/discovery.md` | releases, schedule |
| release adapters (`update/releases.py`) | `../objects/core/releases.md`, `../objects/core/evaluate-execute.md` | discovery |
| dependency parsers (`update/deps.py`) | `../objects/core/dependencies.md`, `../objects/core/evaluate-execute.md` | schedule, harness |
| schedule windows or locks (`update/schedule.py`) | `../objects/core/schedule.md`, `../processes/session-start.md` | deps, releases |
| evaluate/execute policy (`update/evaluate.py`, `update/execute.py`) | `../objects/core/evaluate-execute.md`, `../processes/maintenance-check.md` | discovery parsers |
| harness adapters (`update/harness.py`) | `../objects/adapters/harness.md`, `../processes/session-start.md` | records, store formats |
| findings/report rendering (`update/notify.py`) | `../objects/core/notify.md`, `../objects/adapters/harness.md` | record schemas |
| CLI commands (`update/cli.py`) | `../objects/adapters/cli.md` | stored record schemas |

Outside-in: hook files installed into user projects (`.opencode/plugins/update.js`, `.claude/settings.json`, `.codex/hooks.json`, `.gemini/settings.json`, `.github/hooks/update.json`, `.cursor/hooks.json`) point into this tree via the `update` CLI on PATH; changing CLI command names breaks installed hooks silently. Ask the owner before renaming commands.
