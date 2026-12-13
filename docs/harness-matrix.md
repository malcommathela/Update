# Harness capability matrix

Source of truth: `CAPABILITIES` in `update/harness.py`. Status words: `contract-tested` means the adapter files and the core session-start/observe commands are exercised end to end by automated tests against the documented contract; `experimental` means the adapter is generated from official docs but the binary was not available to test on the implementation machine.

| Harness | `status` | Tested version (implementation machine) | Session lifecycle | Post-tool observation | Context injection | Install scope |
|---|---|---|---|---|---|---|
| OpenCode | contract-tested | opencode 1.18.35 `--version`; plugin contract tests | plugin `session.created` event | `tool.execute.after` hook (tool name only) | CLI prints concise finding lines at session creation | project `.opencode/plugins/update.js` |
| Claude Code | contract-tested | claude 2.1.337 `--version`; settings contract tests | `SessionStart` command hook | `PostToolUse` hook, JSON on stdin | SessionStart stdout becomes session context | project `.claude/settings.json` merged additively |
| Codex CLI | experimental | not installed locally | `SessionStart` in `.codex/hooks.json` (trusted projects) | `PostToolUse` where enabled | version dependent | project `.codex/hooks.json` |
| Gemini CLI | experimental | not installed locally | `SessionStart` in `.gemini/settings.json` | `AfterTool` hook | single JSON object on stdout (`systemMessage`) | project `.gemini/settings.json` |
| GitHub Copilot | experimental | Copilot CLI not installed locally | `sessionStart` in `.github/hooks/update.json` | `postToolUse` hook | hook command stdout | repository `.github/hooks/update.json` |
| Cursor | experimental | cursor binary present locally (banner observed); hook contract tests | `sessionStart` (fire-and-forget) | `postToolUse` hook | `additional_context` JSON | project `.cursor/hooks.json` |

Official references verified during implementation:

- OpenCode plugins: https://opencode.ai/docs/plugins/
- Claude Code hooks: https://code.claude.com/docs/en/hooks
- Codex config and hooks: https://learn.chatgpt.com/docs/config-file/config-advanced
- Gemini CLI hooks: https://geminicli.com/docs/hooks/
- Copilot hooks: https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/use-hooks
- Cursor hooks: https://cursor.com/docs/hooks

Common limitations for every harness: observation forwards only the tool name, the cwd basename and a known package-manager program name; full shell commands are never persisted because they may contain secrets. Scheduling works only while a session is active. Approval gates are the core CLI flags (`--approve`, `--approve-major`), never implicit. Other harnesses beyond the six above are not claimed.
