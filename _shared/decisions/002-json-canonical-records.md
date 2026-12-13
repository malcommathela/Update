# ADR 002 - JSON canonical records in a private local workspace

Status: accepted. Date: 2026-12-13.

Software Inventory and Release History are single JSON objects keyed by stable id / dedup key; Maintenance History is JSON Lines, append-only. Writes are atomic (temp file + fsync + replace) under a cross-platform file lock, so concurrent harness sessions cannot silently lose records. Catalogs under `catalogs/` are generated from the records and never hand-edited. Corrupt files are preserved as `*.corrupt-<timestamp>` copies and reported, never silently overwritten. Real data lives in `UPDATE_WORKSPACE` (default `~/.update/workspace`), outside this repository; the store refuses an in-repo workspace without an explicit override.
