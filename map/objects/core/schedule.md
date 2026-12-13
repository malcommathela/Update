---
type: object
cluster: core
universe: live
status: verified
entity: update/schedule.py
---

# Schedule

Three configurable daily windows in the local timezone, persisted window state, exponential retry backoff, and a reclaimable session lock. No daemon exists.

## Why this shape

Checks must happen during active sessions and never be claimed while dormant. Window identity plus persisted attempts makes "did this window run" answerable from disk alone, across DST and concurrent sessions.

## Shape

- `validate_windows`: exactly three sorted unique `HH:MM` values.
- `window_start`: DST gap shifts forward; fold times resolve by round-trip.
- `due_windows`: overdue windows due now; failed windows wait for `next_retry_at`.
- `record_window_outcome`: one successful catch-up run completes all overdue windows that day.
- `session_lock`: pid/timestamp lock file, reclaimed when stale (>10 min) or the pid is dead.
- `run_due_check`: dedupes concurrent sessions around the injected check.

Citations: `update/schedule.py:67` validate_windows, `update/schedule.py:93` window_start, `update/schedule.py:110` due_windows, `update/schedule.py:195` session_lock, `update/schedule.py:233` run_due_check

## Connected to

- **owns:** window identity and retry timing
- **owned-by:** CLI session-start/observe
- **joins:** store (state/config persistence)
- **looks-like-but-is-not:** not a scheduler service; nothing wakes it

## If you change this

- **Hits:** session-start behavior for every harness, state.json shape
- **Does not hit:** parsers, adapters, evaluation math

## Surfaces

| Surface | Role |
|---|---|
| harness sessions | trigger (start/observe) |
| state.json | reads/writes window outcomes |

## See

- Source: `update/schedule.py`
- Decision: `_shared/decisions/003-session-windows-no-daemon.md`
