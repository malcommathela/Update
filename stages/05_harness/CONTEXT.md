# 05_harness - wire harness sessions to the core

One job: start due checks on session start and observe tool activity, per harness, without claiming visibility the harness does not have.

## Inputs
- Reference (every run): `../../docs/harness-matrix.md`
- Reference (every run): `../../_shared/decisions/004-harness-neutral-core.md`
- Reference (every run): `../../_shared/decisions/003-session-windows-no-daemon.md`

Do NOT load: another harness's adapter files when working on one adapter.

## Process
1. Run `python -m update harness install <harness> --project DIR` (add `--dry-run` to preview).
2. Each adapter runs `python -m update session-start --harness <name>` and `observe` with the tool name only.
3. Three daily windows are evaluated in the local timezone; concurrent sessions dedupe on the session lock.
4. No active harness means no check. `AGENTS.md` cannot wake an inactive harness.

## Outputs
- adapter files in the target project (`.opencode/plugins/`, `.claude/settings.json`, `.codex/hooks.json`, `.gemini/settings.json`, `.github/hooks/update.json`, `.cursor/hooks.json`)

## Check
`python -m unittest tests.test_harness tests.test_schedule` passes; capability status in `docs/harness-matrix.md` matches what was actually tested.
