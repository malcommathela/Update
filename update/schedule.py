from __future__ import annotations

import os
import re
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from datetime import time as dt_time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class ScheduleConfigError(ValueError):
    pass


class SessionLockHeld(RuntimeError):
    pass


@dataclass(frozen=True)
class DueWindow:
    identity: str
    local_date: str
    window_time: str
    start: datetime
    status: str


def default_config(now: datetime | None = None) -> dict[str, Any]:
    tz_name = _local_timezone_name(now)
    return {
        "schema_version": 1,
        "windows": ["09:00", "13:00", "18:00"],
        "timezone": tz_name,
        "backoff_base_seconds": 300,
        "backoff_max_seconds": 3600,
        "allow_background_updates": False,
        "allow_prerelease": False,
        "test_command": None,
    }


def _local_timezone_name(now: datetime | None = None) -> str:
    moment = now or datetime.now()
    tz = moment.astimezone().tzinfo
    if tz is not None:
        key = getattr(tz, "key", None)
        if key:
            return str(key)
    return "UTC"


def resolve_timezone(name: str | None, now: datetime | None = None) -> Any:
    if not name or name in ("local", "Local"):
        moment = now or datetime.now()
        local = moment.astimezone()
        return local.tzinfo or UTC
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ScheduleConfigError(f"unknown timezone: {name}") from exc


def validate_windows(windows: Any) -> list[str]:
    if not isinstance(windows, list) or len(windows) != 3:
        raise ScheduleConfigError("exactly three daily check windows are required")
    cleaned: list[str] = []
    for item in windows:
        text = str(item).strip()
        match = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", text)
        if not match:
            raise ScheduleConfigError(f"window must be HH:MM in 24-hour time: {item}")
        cleaned.append(text)
    if cleaned != sorted(cleaned) or len(set(cleaned)) != 3:
        raise ScheduleConfigError("windows must be unique and sorted ascending")
    return cleaned


def validate_config(config: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(config)
    normalized["windows"] = validate_windows(normalized.get("windows"))
    resolve_timezone(str(normalized.get("timezone", "local")))
    base = normalized.get("backoff_base_seconds", 300)
    maximum = normalized.get("backoff_max_seconds", 3600)
    if not isinstance(base, (int, float)) or not isinstance(maximum, (int, float)) or base <= 0 or maximum < base:
        raise ScheduleConfigError("backoff settings must satisfy 0 < base <= max")
    return normalized


def window_start(day: date, window_time: str, tz: Any) -> datetime:
    hour_text, minute_text = window_time.split(":")
    wall = datetime.combine(day, dt_time(int(hour_text), int(minute_text)), tzinfo=tz)
    roundtrip = wall.astimezone(UTC).astimezone(tz)
    if roundtrip.replace(tzinfo=None) != wall.replace(tzinfo=None):
        gap = roundtrip.replace(tzinfo=None) - wall.replace(tzinfo=None)
        if gap < timedelta(0):
            gap = -gap
        shifted_wall = wall.replace(tzinfo=None) + gap
        return shifted_wall.replace(tzinfo=tz)
    return wall


def _window_identity(day: date, window_time: str) -> str:
    return f"{day.isoformat()}|{window_time}"


def due_windows(now: datetime, config: dict[str, Any], state: dict[str, Any]) -> list[DueWindow]:
    normalized = validate_config(config)
    tz = resolve_timezone(str(normalized.get("timezone", "local")), now)
    local_now = now.astimezone(tz)
    windows_state: dict[str, Any] = state.get("windows", {}) if isinstance(state.get("windows"), dict) else {}
    due: list[DueWindow] = []
    for window_time in normalized["windows"]:
        start = window_start(local_now.date(), str(window_time), tz)
        if local_now < start:
            continue
        identity = _window_identity(local_now.date(), str(window_time))
        entry = windows_state.get(identity, {})
        status = str(entry.get("status", "pending"))
        if status == "completed":
            continue
        next_retry = entry.get("next_retry_at")
        if status == "failed" and isinstance(next_retry, str):
            try:
                retry_at = datetime.fromisoformat(next_retry.replace("Z", "+00:00"))
            except ValueError:
                retry_at = None
            if retry_at is not None and local_now < retry_at.astimezone(tz):
                continue
        due.append(
            DueWindow(
                identity=identity,
                local_date=local_now.date().isoformat(),
                window_time=str(window_time),
                start=start,
                status=status,
            )
        )
    return due


def record_window_outcome(
    state: dict[str, Any],
    due: list[DueWindow],
    *,
    success: bool,
    run_id: str,
    now: datetime,
    config: dict[str, Any],
    error: str | None = None,
) -> dict[str, Any]:
    windows: dict[str, Any] = state.setdefault("windows", {})
    stamp = now.astimezone(UTC).isoformat().replace("+00:00", "Z")
    if success:
        for item in due:
            windows[item.identity] = {
                "status": "completed",
                "attempts": int(windows.get(item.identity, {}).get("attempts", 0)) + 1,
                "last_attempt_at": stamp,
                "completed_at": stamp,
                "next_retry_at": None,
                "run_id": run_id,
                "error": None,
            }
    else:
        base = int(config.get("backoff_base_seconds", 300))
        maximum = int(config.get("backoff_max_seconds", 3600))
        for item in due:
            attempts = int(windows.get(item.identity, {}).get("attempts", 0)) + 1
            delay = min(maximum, base * (2 ** (attempts - 1)))
            retry_at = now.astimezone(UTC) + timedelta(seconds=delay)
            windows[item.identity] = {
                "status": "failed",
                "attempts": attempts,
                "last_attempt_at": stamp,
                "completed_at": None,
                "next_retry_at": retry_at.isoformat().replace("+00:00", "Z"),
                "run_id": run_id,
                "error": (error or "check failed")[:500],
            }
    state["last_check"] = {
        "run_id": run_id,
        "at": stamp,
        "success": success,
        "windows": [item.identity for item in due],
    }
    return state


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


@contextmanager
def session_lock(root: Path, harness: str, stale_seconds: int = 600, now: datetime | None = None) -> Iterator[Path]:
    root.mkdir(parents=True, exist_ok=True)
    lock_path = root / "session.lock.json"
    moment = now or datetime.now(UTC)
    if lock_path.exists():
        stale = True
        try:
            import json

            data = json.loads(lock_path.read_text(encoding="utf-8-sig"))
            acquired = datetime.fromisoformat(str(data.get("acquired_at", "")).replace("Z", "+00:00"))
            age = (moment.astimezone(UTC) - acquired.astimezone(UTC)).total_seconds()
            stale = age > stale_seconds or not _pid_alive(int(data.get("pid", 0)))
        except Exception:
            stale = True
        if stale:
            with suppress(OSError):
                lock_path.unlink()
    payload = f'{{"pid": {os.getpid()}, "harness": "{harness}", "acquired_at": "{moment.astimezone(UTC).isoformat().replace("+00:00", "Z")}"}}\n'
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise SessionLockHeld("another active session is already running maintenance checks") from exc
    try:
        os.write(fd, payload.encode("utf-8"))
        os.close(fd)
        yield lock_path
    finally:
        with suppress(OSError):
            os.unlink(str(lock_path))
        if sys.platform == "win32":
            time.sleep(0)


def run_due_check(
    *,
    root: Path,
    harness: str,
    now: datetime,
    config: dict[str, Any],
    load_state: Callable[[], dict[str, Any]],
    save_outcome: Callable[[dict[str, Any]], None],
    check: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    normalized = validate_config(config)
    state = load_state()
    due = due_windows(now, normalized, state)
    if not due:
        return {"ran": False, "reason": "no-due-window", "windows": []}
    with session_lock(root, harness):
        state = load_state()
        due = due_windows(now, normalized, state)
        if not due:
            return {"ran": False, "reason": "already-completed", "windows": []}
        run_id = f"run-{now.astimezone(UTC).strftime('%Y%m%dT%H%M%SZ')}-{os.getpid()}"
        try:
            summary = check()
        except Exception as exc:
            record_window_outcome(state, due, success=False, run_id=run_id, now=now, config=normalized, error=str(exc))
            save_outcome(state)
            raise
        record_window_outcome(state, due, success=True, run_id=run_id, now=now, config=normalized)
        save_outcome(state)
        return {"ran": True, "run_id": run_id, "windows": [item.identity for item in due], "summary": summary}
