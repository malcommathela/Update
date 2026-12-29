---
type: object
cluster: core
universe: live
status: verified
entity: update/notify.py
---

# Notify

Deduplicated persistent findings, acknowledgement, concise session notification lines and text/markdown/JSON reports.

## Why this shape

Findings must survive the session that produced them without nagging forever: dedup by content hash, persist unacknowledged, surface once per session start.

## Shape

- `finding_id`: hash of component, candidate, status, advisories.
- `persist_findings`: merges into state findings, preserving acknowledgement and first-seen time.
- `pending_findings` / `notify_lines`: actionable lines for session injection.
- `build_report` / `render_report`: discovered, recommended, blocked, advisories, approved/attempted/verified, interrupted `started` events with no terminal outcome (`interrupted_starts`), and maintenance tail sections.

Citations: `update/notify.py:11` finding_id, `update/notify.py:23` persist_findings, `update/notify.py:87` notify_lines, `update/notify.py:129` build_report, `update/notify.py:170` render_report

## Connected to

- **owns:** finding identity and presentation
- **owned-by:** CLI check/plan/report/session-start
- **joins:** evaluate (finding input), store (state)
- **looks-like-but-is-not:** not the record store; findings are derived state, history lives in maintenance.jsonl

## If you change this

- **Hits:** session-start output for every harness, report formats
- **Does not hit:** record schemas, parsers

## Surfaces

| Surface | Role |
|---|---|
| state.json findings | reads/writes |
| harness session output | notification lines |

## See

- Source: `update/notify.py`
