# ADR 003 - Three session-aware windows, no daemon

Status: accepted. Date: 2026-12-13.

Exactly three configurable daily windows (default 09:00, 13:00, 18:00 local) are evaluated when a harness session starts and re-evaluated on tool observation during long sessions. Window identity is `YYYY-MM-DD|HH:MM` in the configured IANA timezone; DST gaps shift forward. Missed windows catch up with a single run that completes all overdue windows that day. Failures retry with exponential backoff persisted in state. A stale session lock (dead pid or older than 10 minutes) is reclaimed. If no harness is active, nothing runs: `AGENTS.md` cannot wake an inactive harness, and there is deliberately no mandatory daemon. Background execution exists only behind the explicit `allow_background_updates` local config flag plus per-update approval.
