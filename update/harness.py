from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from update import records as rec
from update.notify import notify_lines

HARNESSES = ("opencode", "claude", "codex", "gemini", "copilot", "cursor")

CAPABILITIES: dict[str, dict[str, Any]] = {
    "opencode": {
        "session_lifecycle": "plugin event session.created",
        "post_tool_observation": "tool.execute.after hook",
        "shell_visibility": "tool name and args available to the plugin; the adapter forwards only the tool name",
        "context_injection": "plugin runs the core CLI at session creation, captures its stdout, and logs concise finding lines via client.app.log",
        "notifications": "session-created plugin output surfaces through the normal session/log surface",
        "approval_gates": "core CLI approval flags; the harness prompt remains the human gate",
        "scheduling": "session.created plus tool.execute.after re-checks due windows during long sessions",
        "install_scope": "project .opencode/plugins/update.js",
        "limitations": ["Commands run through the Update CLI, never through shell interpolation of tool input."],
        "status": "contract-tested",
        "tested_version": "opencode 1.18.35 (local --version; plugin contract tests)",
        "docs": "https://opencode.ai/docs/plugins/",
    },
    "claude": {
        "session_lifecycle": "SessionStart command hook in .claude/settings.json",
        "post_tool_observation": "PostToolUse command hook receives event JSON on stdin",
        "shell_visibility": "Bash tool calls are visible to the hook payload; only the tool name and cwd basename are persisted",
        "context_injection": "SessionStart hook stdout is added as session context",
        "notifications": "findings are printed by the SessionStart hook and persisted for later sessions",
        "approval_gates": "core CLI approval flags",
        "scheduling": "SessionStart plus PostToolUse due-window re-checks",
        "install_scope": "project .claude/settings.json (merged additively)",
        "limitations": ["Hook commands are shell commands defined by the user project; installation is explicit."],
        "status": "contract-tested",
        "tested_version": "claude 2.1.337 (local --version; settings contract tests)",
        "docs": "https://code.claude.com/docs/en/hooks",
    },
    "codex": {
        "session_lifecycle": "SessionStart hook in .codex/hooks.json (trusted projects only)",
        "post_tool_observation": "PostToolUse hook where enabled by the Codex version",
        "shell_visibility": "hook payload dependent; only tool name and cwd basename are persisted",
        "context_injection": "hook stdout handling is version dependent",
        "notifications": "findings persisted and printed by the hook command",
        "approval_gates": "core CLI approval flags",
        "scheduling": "SessionStart hook",
        "install_scope": "project .codex/hooks.json (merged additively)",
        "limitations": [
            "Project-local hooks load only in trusted projects; binary was not present on the implementation machine."
        ],
        "status": "experimental",
        "tested_version": "not installed locally",
        "docs": "https://learn.chatgpt.com/docs/config-file/config-advanced",
    },
    "gemini": {
        "session_lifecycle": "SessionStart hook in .gemini/settings.json",
        "post_tool_observation": "AfterTool hook",
        "shell_visibility": "hook payload dependent; only tool name and cwd basename are persisted",
        "context_injection": "hook stdout must be a single JSON object; the CLI emits systemMessage JSON in gemini format mode",
        "notifications": "systemMessage JSON from session-start",
        "approval_gates": "core CLI approval flags",
        "scheduling": "SessionStart plus AfterTool due-window re-checks",
        "install_scope": "project .gemini/settings.json (merged additively)",
        "limitations": ["Binary was not present on the implementation machine."],
        "status": "experimental",
        "tested_version": "not installed locally",
        "docs": "https://geminicli.com/docs/hooks/",
    },
    "copilot": {
        "session_lifecycle": "sessionStart hook in .github/hooks/update.json",
        "post_tool_observation": "postToolUse hook",
        "shell_visibility": "hook payload dependent; bash and powershell command variants are both declared",
        "context_injection": "hook command stdout",
        "notifications": "findings printed by the hook command and persisted",
        "approval_gates": "core CLI approval flags",
        "scheduling": "sessionStart hook",
        "install_scope": "repository .github/hooks/update.json",
        "limitations": ["Copilot CLI was not installed on the implementation machine."],
        "status": "experimental",
        "tested_version": "not installed locally",
        "docs": "https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/use-hooks",
    },
    "cursor": {
        "session_lifecycle": "sessionStart hook in .cursor/hooks.json",
        "post_tool_observation": "postToolUse hook",
        "shell_visibility": "postToolUse payload includes tool name and cwd; only tool name and cwd basename are persisted",
        "context_injection": "additional_context JSON in cursor format mode",
        "notifications": "additional_context from session-start when Cursor honors it",
        "approval_gates": "core CLI approval flags",
        "scheduling": "sessionStart plus postToolUse due-window re-checks",
        "install_scope": "project .cursor/hooks.json (merged additively)",
        "limitations": ["sessionStart is fire-and-forget in Cursor; findings are also persisted for the next session."],
        "status": "experimental",
        "tested_version": "cursor present locally (version banner observed; hook contract tests)",
        "docs": "https://cursor.com/docs/hooks",
    },
}

KNOWN_PM_PROGRAMS = {"npm", "pnpm", "yarn", "pip", "pip3", "uv", "poetry", "cargo", "go", "brew", "docker", "git"}
_MARKER = "update session-start"
_TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _command(harness: str, action: str, *, fmt: str | None = None, python_cmd: str = "python") -> str:
    command = f"{python_cmd} -m update {action} --harness {harness}"
    if fmt:
        command += f" --format {fmt}"
    return command


def opencode_plugin_js(*, python_cmd: str = "python") -> str:
    lines = [
        'import { spawn } from "node:child_process";',
        "",
        "export const UpdatePlugin = async ({ client } = {}) => {",
        f"  const python = {json.dumps(python_cmd)};",
        "  const run = (args) => new Promise((resolve) => {",
        "    try {",
        '      const child = spawn(python, ["-m", "update", ...args], { stdio: ["ignore", "pipe", "ignore"] });',
        '      let output = "";',
        '      child.stdout?.on("data", (chunk) => { output += chunk; });',
        '      child.on("close", async () => {',
        "        const text = output.trim();",
        "        if (text) {",
        "          try {",
        '            await client?.app?.log({ body: { service: "update", level: "info", message: text } });',
        "          } catch {",
        "            console.log(text);",
        "          }",
        "        }",
        "        resolve();",
        "      });",
        '      child.on("error", () => resolve());',
        "    } catch (error) {",
        "      resolve();",
        "    }",
        "  });",
        "  return {",
        "    event: async ({ event }) => {",
        '      if (event.type === "session.created") {',
        '        await run(["session-start", "--harness", "opencode"]);',
        "      }",
        "    },",
        '    "tool.execute.after": async (input) => {',
        '      const tool = String(input.tool || "");',
        "      if (/^[A-Za-z0-9_.-]+$/.test(tool)) {",
        '        await run(["observe", "--harness", "opencode", "--tool", tool]);',
        "      }",
        "    },",
        "  };",
        "};",
        "",
    ]
    return "\n".join(lines)


def claude_settings(*, python_cmd: str = "python") -> dict[str, Any]:
    return {
        "hooks": {
            "SessionStart": [
                {
                    "matcher": "",
                    "hooks": [
                        {
                            "type": "command",
                            "command": _command("claude", "session-start", python_cmd=python_cmd),
                            "timeout": 120,
                        }
                    ],
                }
            ],
            "PostToolUse": [
                {
                    "matcher": "",
                    "hooks": [
                        {
                            "type": "command",
                            "command": _command("claude", "observe", python_cmd=python_cmd),
                            "timeout": 120,
                        }
                    ],
                }
            ],
        }
    }


def codex_hooks(*, python_cmd: str = "python") -> dict[str, Any]:
    return {
        "hooks": {
            "SessionStart": [
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": _command("codex", "session-start", python_cmd=python_cmd),
                            "timeout": 120,
                        }
                    ]
                }
            ],
            "PostToolUse": [
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": _command("codex", "observe", python_cmd=python_cmd),
                            "timeout": 120,
                        }
                    ]
                }
            ],
        }
    }


def gemini_settings(*, python_cmd: str = "python") -> dict[str, Any]:
    return {
        "hooks": {
            "SessionStart": [
                {
                    "matcher": "startup",
                    "hooks": [
                        {
                            "name": "update-session-start",
                            "type": "command",
                            "command": _command("gemini", "session-start", fmt="gemini", python_cmd=python_cmd),
                            "timeout": 120000,
                        }
                    ],
                }
            ],
            "AfterTool": [
                {
                    "matcher": "",
                    "hooks": [
                        {
                            "name": "update-observe",
                            "type": "command",
                            "command": _command("gemini", "observe", fmt="gemini", python_cmd=python_cmd),
                            "timeout": 120000,
                        }
                    ],
                }
            ],
        }
    }


def copilot_hooks(*, python_cmd: str = "python") -> dict[str, Any]:
    start = _command("copilot", "session-start", python_cmd=python_cmd)
    observe = _command("copilot", "observe", python_cmd=python_cmd)
    return {
        "version": 1,
        "hooks": {
            "sessionStart": [{"type": "command", "bash": start, "powershell": start, "timeoutSec": 120}],
            "postToolUse": [{"type": "command", "bash": observe, "powershell": observe, "timeoutSec": 120}],
        },
    }


def cursor_hooks(*, python_cmd: str = "python") -> dict[str, Any]:
    return {
        "version": 1,
        "hooks": {
            "sessionStart": [{"command": _command("cursor", "session-start", fmt="cursor", python_cmd=python_cmd)}],
            "postToolUse": [{"command": _command("cursor", "observe", fmt="cursor", python_cmd=python_cmd)}],
        },
    }


def adapter_files(harness: str, *, python_cmd: str = "python") -> dict[str, str]:
    if harness == "opencode":
        return {".opencode/plugins/update.js": opencode_plugin_js(python_cmd=python_cmd)}
    if harness == "claude":
        return {".claude/settings.json": json.dumps(claude_settings(python_cmd=python_cmd), indent=2) + "\n"}
    if harness == "codex":
        return {".codex/hooks.json": json.dumps(codex_hooks(python_cmd=python_cmd), indent=2) + "\n"}
    if harness == "gemini":
        return {".gemini/settings.json": json.dumps(gemini_settings(python_cmd=python_cmd), indent=2) + "\n"}
    if harness == "copilot":
        return {".github/hooks/update.json": json.dumps(copilot_hooks(python_cmd=python_cmd), indent=2) + "\n"}
    if harness == "cursor":
        return {".cursor/hooks.json": json.dumps(cursor_hooks(python_cmd=python_cmd), indent=2) + "\n"}
    raise ValueError(f"unknown harness: {harness}")


def _contains_marker(value: Any) -> bool:
    if isinstance(value, str):
        return _MARKER in value
    if isinstance(value, dict):
        return any(_contains_marker(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_marker(item) for item in value)
    return False


def _merge_hooks(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    merged = dict(existing)
    merged_hooks = dict(merged.get("hooks", {})) if isinstance(merged.get("hooks"), dict) else {}
    incoming_hooks = incoming.get("hooks", {}) if isinstance(incoming.get("hooks"), dict) else {}
    for event, entries in incoming_hooks.items():
        current = merged_hooks.get(event, [])
        if not isinstance(current, list):
            current = []
        kept = [entry for entry in current if not _contains_marker(entry)]
        merged_hooks[event] = kept + list(entries) if isinstance(entries, list) else kept
    merged["hooks"] = merged_hooks
    if "version" not in merged and "version" in incoming:
        merged["version"] = incoming["version"]
    return merged


def _strip_our_hooks(data: dict[str, Any]) -> dict[str, Any]:
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return data
    cleaned: dict[str, Any] = {}
    for event, entries in hooks.items():
        if isinstance(entries, list):
            kept = [entry for entry in entries if not _contains_marker(entry)]
            if kept:
                cleaned[event] = kept
        else:
            cleaned[event] = entries
    if cleaned:
        data["hooks"] = cleaned
    else:
        data.pop("hooks", None)
    return data


def install_adapter(
    harness: str, project_dir: Path, *, dry_run: bool = False, python_cmd: str = "python"
) -> dict[str, Any]:
    if harness not in HARNESSES:
        raise ValueError(f"unknown harness: {harness}")
    files = adapter_files(harness, python_cmd=python_cmd)
    planned: list[dict[str, Any]] = []
    for relative, content in files.items():
        target = project_dir / relative
        action = "create"
        if target.is_file():
            if harness == "opencode":
                existing_text = target.read_text(encoding="utf-8-sig")
                if existing_text.strip() == content.strip():
                    action = "unchanged"
                elif _MARKER in existing_text or "UpdatePlugin" in existing_text:
                    action = "update"
                else:
                    raise ValueError(f"refusing to overwrite unrelated file: {relative}")
            else:
                try:
                    existing = json.loads(target.read_text(encoding="utf-8-sig"))
                except (OSError, json.JSONDecodeError) as exc:
                    raise ValueError(f"refusing to merge into unreadable JSON file: {relative}") from exc
                incoming = json.loads(content)
                merged = _merge_hooks(existing if isinstance(existing, dict) else {}, incoming)
                content = json.dumps(merged, indent=2) + "\n"
                action = "merge"
        planned.append({"path": relative, "action": action, "content": content})
    if dry_run:
        return {
            "harness": harness,
            "dry_run": True,
            "files": [{"path": item["path"], "action": item["action"]} for item in planned],
        }
    written: list[str] = []
    for item in planned:
        target = project_dir / str(item["path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(item["content"]), encoding="utf-8", newline="\n")
        written.append(str(item["path"]))
    return {
        "harness": harness,
        "dry_run": False,
        "files": written,
        "actions": [{"path": item["path"], "action": item["action"]} for item in planned],
    }


def uninstall_adapter(harness: str, project_dir: Path, *, dry_run: bool = False) -> dict[str, Any]:
    if harness not in HARNESSES:
        raise ValueError(f"unknown harness: {harness}")
    files = adapter_files(harness)
    actions: list[dict[str, Any]] = []
    for relative in files:
        target = project_dir / relative
        if not target.is_file():
            actions.append({"path": relative, "action": "absent"})
            continue
        if harness == "opencode":
            text = target.read_text(encoding="utf-8-sig")
            if "UpdatePlugin" not in text and _MARKER not in text:
                actions.append({"path": relative, "action": "kept-unrelated"})
                continue
            actions.append({"path": relative, "action": "remove"})
            if not dry_run:
                target.unlink()
        else:
            try:
                data = json.loads(target.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                actions.append({"path": relative, "action": "kept-unreadable"})
                continue
            if not isinstance(data, dict):
                actions.append({"path": relative, "action": "kept-unrelated"})
                continue
            cleaned = _strip_our_hooks(dict(data))
            if cleaned.get("hooks") or cleaned:
                actions.append({"path": relative, "action": "strip-update-hooks"})
                if not dry_run:
                    target.write_text(json.dumps(cleaned, indent=2) + "\n", encoding="utf-8", newline="\n")
            else:
                actions.append({"path": relative, "action": "remove"})
                if not dry_run:
                    target.unlink()
    return {"harness": harness, "dry_run": dry_run, "actions": actions}


def extract_observation(payload: dict[str, Any], *, harness: str, tool_override: str | None = None) -> dict[str, Any]:
    tool = tool_override or str(payload.get("tool_name") or payload.get("tool") or payload.get("toolName") or "")
    if not _TOOL_NAME_RE.match(tool):
        tool = "unknown"
    cwd = str(payload.get("cwd") or payload.get("workingDirectory") or "")
    cwd_name = Path(cwd).name if cwd else None
    program: str | None = None
    candidates = [
        payload.get("tool_input"),
        payload.get("input"),
        payload.get("args"),
    ]
    for candidate in candidates:
        if isinstance(candidate, dict):
            command = candidate.get("command")
            if isinstance(command, str) and command.strip():
                first = command.strip().split()[0]
                program = Path(first).name.lower()
                break
    if program not in KNOWN_PM_PROGRAMS:
        program = None
    return {
        "at": rec.now_iso(),
        "harness": harness,
        "tool": tool,
        "cwd_name": cwd_name,
        "program": program,
        "pm_activity": program is not None,
    }


def record_observation(state: dict[str, Any], observation: dict[str, Any]) -> dict[str, Any]:
    observations = state.setdefault("observations", [])
    observations.append(observation)
    del observations[:-200]
    return observation


def format_harness_output(harness: str, fmt: str, lines: list[str]) -> str:
    text = "\n".join(lines)
    if fmt == "gemini" or harness == "gemini" and fmt == "gemini":
        return json.dumps({"systemMessage": text}, ensure_ascii=False)
    if fmt == "cursor":
        return json.dumps({"additional_context": text}, ensure_ascii=False)
    return text


def session_start_lines(
    state: dict[str, Any], *, check_summary: dict[str, Any] | None = None, lock_held: bool = False
) -> list[str]:
    if lock_held:
        return ["Update: another session is running maintenance checks; this session skipped duplicate work."]
    lines: list[str] = []
    if check_summary and check_summary.get("ran"):
        windows = ", ".join(check_summary.get("windows", []))
        lines.append(f"Update: maintenance check ran for due window(s): {windows}.")
    lines.extend(notify_lines(state))
    return lines


def observe_and_maybe_check(
    state: dict[str, Any],
    payload: dict[str, Any],
    *,
    harness: str,
    tool_override: str | None = None,
    due_check: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    observation = extract_observation(payload, harness=harness, tool_override=tool_override)
    record_observation(state, observation)
    summary: dict[str, Any] | None = None
    if due_check is not None:
        summary = due_check()
    return {"observation": observation, "check": summary}
