---
type: process
status: verified
consumes: [../objects/adapters/harness.md, ../objects/core/schedule.md, ../objects/core/notify.md]
produces: [../objects/core/store.md]
---

# session-start

A harness session starts (or observes a tool), the first session runs discovery plus a check immediately, due windows re-run both once per window, and concise finding lines go back into native context.

## Input -> Movement -> Output

Input is a native lifecycle event translated by an adapter into `session-start` or `observe`. Movement loads config/state, computes due windows in the local timezone, takes the session lock, runs the check pipeline with automatic rediscovery when due (or immediately on the first-ever check), and records window outcomes with backoff on failure. Output is native-format notification text (plain, Gemini JSON, or Cursor JSON; OpenCode plugin logs the lines) plus persisted findings for later sessions.

## Why this shape

Sessions are the only reliable trigger available without a daemon. Locking and persisted window state make concurrent and long sessions safe, and failures retry instead of vanishing.

## Steps

1. Adapter fires: `update/harness.py` generators per harness.
2. Core decides due windows and dedupes: `update/schedule.py:244` run_due_check.
3. Pipeline runs and findings persist: `update/cli.py:104`; lines formatted by `update/harness.py:451` format_harness_output.

## If you change this

- **Hits:** every harness adapter's output contract, state.json windows shape
- **Does not hit:** parsers, evaluation math

## Surfaces

| Surface | Role |
|---|---|
| harness session | input trigger and output surface |
| local workspace | writes state, records, findings |

## See

- Objects: `../objects/core/schedule.md`
- Source: `update/cli.py`, `update/schedule.py`
