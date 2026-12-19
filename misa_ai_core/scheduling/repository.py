"""Atomic local storage for reminders and personal recurring schedules."""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from datetime import date, datetime
from pathlib import Path
from threading import RLock
from zoneinfo import ZoneInfo

from ..config.settings import BASE_DIR, get_secret

SCHEDULES_PATH = BASE_DIR / "memory" / "schedules.json"
_lock = RLock()
RECURRENCES = {"once", "daily", "weekdays", "weekly"}
DAYS = {"MO", "TU", "WE", "TH", "FR", "SA", "SU"}
STATUSES = {"pending_calendar", "active_local", "active_calendar", "fired", "cancelled"}


def _empty() -> dict:
    return {"reminders": [], "schedules": []}


def _load(path: Path | None = None) -> dict:
    path = path or SCHEDULES_PATH
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _empty()
    except json.JSONDecodeError as exc:
        raise RuntimeError("Reminder store is invalid JSON; Misa left the file untouched.") from exc
    if not isinstance(stored, dict):
        raise RuntimeError("Reminder store has an invalid structure.")
    return {key: stored.get(key, []) if isinstance(stored.get(key, []), list) else []
            for key in _empty()}


def _save(data: dict, path: Path | None = None) -> None:
    path = path or SCHEDULES_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=".schedules-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(name, 0o600)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def snapshot() -> dict:
    with _lock:
        return _load()


def _string(value, name: str, limit: int = 300) -> str:
    result = str(value or "").strip()
    if not result:
        raise ValueError(f"{name} is required")
    if len(result) > limit:
        raise ValueError(f"{name} is too long")
    return result


def _advance(value) -> int:
    minutes = int(value)
    if minutes < 0 or minutes > 1440:
        raise ValueError("Advance reminder must be between 0 and 1440 minutes")
    return minutes


def _timezone(value: str | None) -> str:
    zone = str(value or get_secret("MISA_TIMEZONE", "Asia/Kolkata"))
    ZoneInfo(zone)
    return zone


def create_reminder(title: str, due_at: str, advance_minutes: int = 0,
                    timezone: str | None = None) -> dict:
    """Create a durable, one-time in-app reminder."""
    title = _string(title, "Reminder title")
    zone = _timezone(timezone)
    due = datetime.fromisoformat(_string(due_at, "Due date and time"))
    if due.tzinfo is None:
        due = due.replace(tzinfo=ZoneInfo(zone))
    reminder = {"id": uuid.uuid4().hex[:12], "title": title,
                "due_at": due.isoformat(), "timezone": zone,
                "advance_minutes": _advance(advance_minutes),
                "status": "active_local", "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "last_notified_at": ""}
    with _lock:
        data = _load()
        data["reminders"].append(reminder)
        _save(data)
    return reminder


def create_schedule(title: str, time_of_day: str, recurrence: str = "daily",
                    start_date: str | None = None, days: list[str] | None = None,
                    timezone: str | None = None, advance_minutes: int = 15,
                    destination: str = "calendar", duration_minutes: int | None = None,
                    status: str = "pending_calendar") -> dict:
    """Persist a one-time or recurring target time without inventing event length."""
    title = _string(title, "Schedule title")
    zone = _timezone(timezone)
    recurrence = str(recurrence or "once").lower()
    if recurrence not in RECURRENCES:
        raise ValueError("Recurrence must be once, daily, weekdays, or weekly")
    try:
        parsed_time = datetime.strptime(time_of_day, "%H:%M").time()
    except (TypeError, ValueError) as exc:
        raise ValueError("Schedule time must use 24-hour HH:MM format") from exc
    begins = date.fromisoformat(start_date) if start_date else datetime.now(ZoneInfo(zone)).date()
    selected_days = [str(day).upper() for day in (days or [])]
    if any(day not in DAYS for day in selected_days):
        raise ValueError("Weekly days must be two-letter weekday codes")
    if recurrence == "weekly" and not selected_days:
        selected_days = [begins.strftime("%a").upper()[:2]]
        selected_days = [{"MO": "MO", "TU": "TU", "WE": "WE", "TH": "TH",
                          "FR": "FR", "SA": "SA", "SU": "SU"}[selected_days[0]]]
    if recurrence != "weekly" and selected_days:
        raise ValueError("Select days only for a weekly schedule")
    if start_date is None and recurrence != "once":
        now = datetime.now(ZoneInfo(zone))
        scheduled_today = datetime.combine(now.date(), parsed_time, ZoneInfo(zone))
        if now >= scheduled_today:
            begins = now.date() + timedelta(days=1)
            if recurrence == "weekdays":
                while begins.weekday() >= 5:
                    begins += timedelta(days=1)
            elif recurrence == "weekly":
                while begins.strftime("%a").upper()[:2] not in selected_days:
                    begins += timedelta(days=1)
    if destination not in {"calendar", "local"}:
        raise ValueError("Destination must be calendar or local")
    if status not in {"pending_calendar", "active_local"}:
        raise ValueError("Invalid initial schedule status")
    duration = int(duration_minutes) if duration_minutes is not None else None
    if duration is not None and not 1 <= duration <= 1440:
        raise ValueError("Calendar event duration must be between 1 and 1440 minutes")
    schedule = {"id": uuid.uuid4().hex[:12], "title": title,
                "time": parsed_time.strftime("%H:%M"), "start_date": begins.isoformat(),
                "recurrence": recurrence, "days": selected_days,
                "timezone": zone, "advance_minutes": _advance(advance_minutes),
                "destination": destination, "duration_minutes": duration,
                "status": status, "calendar_event_id": "",
                "last_notified_occurrence": "",
                "created_at": datetime.now().astimezone().isoformat(timespec="seconds")}
    with _lock:
        data = _load()
        data["schedules"].append(schedule)
        _save(data)
    return schedule


def update_schedule(schedule_id: str, **changes) -> dict:
    allowed = {"status", "calendar_event_id", "duration_minutes", "last_notified_occurrence", "destination"}
    with _lock:
        data = _load()
        schedule = next((item for item in data["schedules"] if item["id"] == schedule_id), None)
        if not schedule:
            raise ValueError("Schedule was not found")
        for key, value in changes.items():
            if key not in allowed or value is None:
                continue
            if key == "status" and value not in STATUSES:
                raise ValueError("Invalid schedule status")
            if key == "duration_minutes":
                value = int(value)
                if not 1 <= value <= 1440:
                    raise ValueError("Calendar event duration must be between 1 and 1440 minutes")
            schedule[key] = value
        _save(data)
        return schedule


def update_reminder(reminder_id: str, **changes) -> dict:
    with _lock:
        data = _load()
        reminder = next((item for item in data["reminders"] if item["id"] == reminder_id), None)
        if not reminder:
            raise ValueError("Reminder was not found")
        if changes.get("status") not in {None, "active_local", "fired", "cancelled"}:
            raise ValueError("Invalid reminder status")
        if "status" in changes:
            reminder["status"] = changes["status"]
        if "last_notified_at" in changes:
            reminder["last_notified_at"] = changes["last_notified_at"]
        _save(data)
        return reminder


def cancel(item_id: str) -> dict:
    with _lock:
        data = _load()
        for group in ("schedules", "reminders"):
            item = next((entry for entry in data[group] if entry["id"] == item_id), None)
            if item:
                item["status"] = "cancelled"
                _save(data)
                return item
    raise ValueError("Schedule or reminder was not found")
