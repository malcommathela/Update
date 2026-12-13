# ADR 004 - Harness-neutral core, thin native adapters

Status: accepted. Date: 2026-12-13.

All behavior lives in the CLI (`session-start`, `observe`, `check`, `plan`, `update`, `report`). Adapters only translate native lifecycle events into those commands and native output shapes back (plain text, Gemini `systemMessage` JSON, Cursor `additional_context` JSON). Observation persists only the tool name, cwd basename and known package-manager program name - never full shell commands, which may contain secrets. Anything a harness cannot actually deliver is marked experimental in the capability matrix instead of being claimed.
