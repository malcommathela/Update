---
type: object
cluster: adapters
universe: live
status: verified
entity: update/harness.py
---

# Harness adapters

Capability matrix plus installable thin adapters for OpenCode, Claude Code, Codex, Gemini CLI, GitHub Copilot and Cursor. Adapters translate native lifecycle events into `session-start`/`observe` CLI calls and native output shapes back.

## Why this shape

The core must not know harness quirks: Gemini needs JSON-only stdout, Cursor wants `additional_context`, Claude injects SessionStart stdout, OpenCode is a JS plugin. Isolating those quirks keeps one tested core.

## Shape

- `CAPABILITIES`: per-harness lifecycle, observation, injection, notification, approval, scheduling, install scope, limitations, status (`contract-tested` for OpenCode/Claude, `experimental` otherwise).
- Generators: `opencode_plugin_js` (spawn argv, tool-name regex gate), `claude_settings`, `codex_hooks`, `gemini_settings`, `copilot_hooks`, `cursor_hooks`.
- `install_adapter` / `uninstall_adapter`: additive JSON merge, refuses unrelated overwrites, removal only of Update entries.
- `extract_observation`: tool name, cwd basename, known PM program only.

Citations: `update/harness.py:14` CAPABILITIES table, `update/harness.py:115` opencode_plugin_js, `update/harness.py:325` install_adapter, `update/harness.py:413` extract_observation

## Connected to

- **owns:** native event wiring and output formats
- **owned-by:** CLI harness/session-start/observe commands
- **joins:** notify (lines), schedule (due checks via observe)
- **looks-like-but-is-not:** not new agent runtime features; no visibility beyond what each harness emits

## If you change this

- **Hits:** installed hook files in user projects (outside this repo), matrix docs
- **Does not hit:** record schemas, evaluation, discovery

## Surfaces

| Surface | Role |
|---|---|
| target project config files | writes on explicit install |
| harness session | reads lifecycle events via hooks |

## See

- Source: `update/harness.py`
- Matrix: `docs/harness-matrix.md`
