import json
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from update.schedule import (
    SessionLockHeld,
    due_windows,
    record_window_outcome,
    run_due_check,
    session_lock,
    validate_windows,
    window_start,
)


class ScheduleTests(unittest.TestCase):
    def config(self) -> dict:
        return {
            "windows": ["09:00", "13:00", "18:00"],
            "timezone": "America/New_York",
            "backoff_base_seconds": 300,
            "backoff_max_seconds": 3600,
        }

    def test_exactly_three_sorted_windows(self) -> None:
        self.assertEqual(validate_windows(["09:00", "13:00", "18:00"]), ["09:00", "13:00", "18:00"])
        with self.assertRaises(ValueError):
            validate_windows(["09:00", "13:00"])
        with self.assertRaises(ValueError):
            validate_windows(["13:00", "09:00", "18:00"])

    def test_due_and_missed_window_catch_up_once(self) -> None:
        now = datetime(2026, 6, 1, 20, 0, tzinfo=ZoneInfo("America/New_York"))
        state: dict = {"windows": {}}
        due = due_windows(now, self.config(), state)
        self.assertEqual([item.window_time for item in due], ["09:00", "13:00", "18:00"])
        record_window_outcome(state, due, success=True, run_id="r1", now=now, config=self.config())
        self.assertEqual(due_windows(now, self.config(), state), [])

    def test_not_due_before_first_window(self) -> None:
        now = datetime(2026, 6, 1, 8, 0, tzinfo=ZoneInfo("America/New_York"))
        self.assertEqual(due_windows(now, self.config(), {"windows": {}}), [])

    def test_dst_spring_gap_shifts_forward(self) -> None:
        tz = ZoneInfo("America/New_York")
        start = window_start(datetime(2026, 3, 8).date(), "02:30", tz)
        local = start.astimezone(tz)
        self.assertEqual((local.hour, local.minute), (3, 30))

    def test_retry_backoff_delays_redue(self) -> None:
        now = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
        config = {
            "windows": ["09:00", "13:00", "18:00"],
            "timezone": "UTC",
            "backoff_base_seconds": 300,
            "backoff_max_seconds": 3600,
        }
        state: dict = {"windows": {}}
        due = due_windows(now, config, state)
        record_window_outcome(state, due, success=False, run_id="r1", now=now, config=config, error="boom")
        self.assertEqual(due_windows(now, config, state), [])
        later = datetime(2026, 6, 1, 10, 6, tzinfo=UTC)
        self.assertNotEqual(due_windows(later, config, state), [])

    def test_concurrent_session_lock_blocks_second(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with (
                session_lock(root, "opencode", now=datetime(2026, 6, 1, tzinfo=UTC)),
                self.assertRaises(SessionLockHeld),
                session_lock(root, "claude", now=datetime(2026, 6, 1, tzinfo=UTC)),
            ):
                pass

    def test_stale_lock_is_reclaimed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "session.lock.json").write_text(
                json.dumps({"pid": 999999, "harness": "old", "acquired_at": "2026-01-01T00:00:00Z"}), encoding="utf-8"
            )
            with session_lock(root, "opencode", now=datetime(2026, 6, 2, tzinfo=UTC)):
                self.assertTrue((root / "session.lock.json").exists())

    def test_run_due_check_deduplicates(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            state: dict = {"windows": {}}
            now = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
            config = {
                "windows": ["09:00", "13:00", "18:00"],
                "timezone": "UTC",
                "backoff_base_seconds": 300,
                "backoff_max_seconds": 3600,
            }
            calls: list[int] = []

            def save(updated: dict) -> None:
                state.clear()
                state.update(updated)

            result = run_due_check(
                root=Path(temp),
                harness="opencode",
                now=now,
                config=config,
                load_state=lambda: dict(state),
                save_outcome=save,
                check=lambda: calls.append(1) or {"ok": True},
            )
            self.assertTrue(result["ran"])
            second = run_due_check(
                root=Path(temp),
                harness="claude",
                now=now,
                config=config,
                load_state=lambda: dict(state),
                save_outcome=save,
                check=lambda: calls.append(1) or {"ok": True},
            )
            self.assertFalse(second["ran"])
            self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
