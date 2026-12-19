"""Manage local reminder delivery and optional Google Calendar activation."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ..config.settings import get_secret
from ..tools import google_calendar
from . import repository


def _recurrence_rule(schedule: dict) -> str:
    recurrence = schedule["recurrence"]
    if recurrence == "daily":
        return "RRULE:FREQ=DAILY"
    if recurrence == "weekdays":
        return "RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"
    if recurrence == "weekly":
        return "RRULE:FREQ=WEEKLY;BYDAY=" + ",".join(schedule["days"])
    return ""


def _calendar_event(schedule: dict, duration_minutes: int | None = None) -> dict:
    duration = duration_minutes or schedule.get("duration_minutes")
    if not duration:
        raise ValueError("How long should this calendar event be? Please provide a duration in minutes.")
    zone_name = schedule["timezone"]
    zone = ZoneInfo(zone_name)
    day = date.fromisoformat(schedule["start_date"])
    hour, minute = (int(part) for part in schedule["time"].split(":"))
    start = datetime.combine(day, time(hour, minute), zone)
    end = start + timedelta(minutes=int(duration))
    event_id = "misa-schedule-" + schedule["id"]
    if schedule["recurrence"] == "once":
        return google_calendar.create_event(
            schedule["title"], start, end, event_id=event_id,
            reminder_minutes=schedule["advance_minutes"],
        )
    return google_calendar.create_recurring_event(
        schedule["title"], start, end, _recurrence_rule(schedule), zone_name,
        event_id=event_id, reminder_minutes=schedule["advance_minutes"],
    )


def create_schedule(title: str, time_of_day: str, recurrence: str = "once",
                    start_date: str | None = None, days: list[str] | None = None,
                    timezone: str | None = None, advance_minutes: int = 15,
                    destination: str = "local", duration_minutes: int | None = None) -> dict:
    """Save a local or calendar-bound schedule and accurately retain its state."""
    connected = google_calendar.is_connected()
    if destination == "calendar" and connected and duration_minutes is None:
        raise ValueError("Ask how long the calendar event should last before creating it.")
    status = "pending_calendar" if destination == "calendar" and not connected else "active_local"
    schedule = repository.create_schedule(
        title, time_of_day, recurrence, start_date, days, timezone,
        advance_minutes, destination, duration_minutes, status,
    )
    if status == "pending_calendar":
        return {"schedule": schedule, "status": status,
                "message": "Google Calendar is disconnected. The schedule is saved locally as pending, is not active, and no calendar event or active reminder was created."}
    if destination == "local":
        return {"schedule": schedule, "status": "active_local",
                "message": "Local Misa reminder is active while Misa is running; it is not a device alarm."}
    try:
        event = _calendar_event(schedule)
    except Exception as exc:
        return {"schedule": schedule, "status": "pending_calendar",
                "message": f"Calendar activation was not confirmed; schedule remains pending. {type(exc).__name__}."}
    activated = repository.update_schedule(schedule["id"], status="active_calendar",
                                          calendar_event_id=event["id"])
    return {"schedule": activated, "status": "active_calendar", "calendar_event": event}


def activate_local(schedule_id: str) -> dict:
    """Explicitly approve a pending calendar plan as an in-app local schedule."""
    data = repository.snapshot()
    schedule = next((item for item in data["schedules"] if item["id"] == schedule_id), None)
    if not schedule or schedule["status"] != "pending_calendar":
        raise ValueError("Pending schedule was not found")
    return repository.update_schedule(schedule_id, status="active_local", destination="local")


def sync_calendar(schedule_id: str, duration_minutes: int | None = None) -> dict:
    """Sync a pending schedule after authorization and confirm only on API success."""
    if not google_calendar.is_connected():
        raise ValueError("Google Calendar is disconnected. This schedule remains pending.")
    data = repository.snapshot()
    schedule = next((item for item in data["schedules"] if item["id"] == schedule_id), None)
    if not schedule or schedule["status"] != "pending_calendar":
        raise ValueError("Pending schedule was not found")
    if duration_minutes is None and not schedule.get("duration_minutes"):
        raise ValueError("How long should this calendar event last? Please provide a duration in minutes.")
    if duration_minutes is not None:
        schedule = repository.update_schedule(schedule_id, duration_minutes=duration_minutes)
    event = _calendar_event(schedule, duration_minutes)
    activated = repository.update_schedule(schedule_id, status="active_calendar",
                                          destination="calendar", calendar_event_id=event["id"])
    return {"schedule": activated, "status": "active_calendar", "calendar_event": event}


def complete_reminder(reminder_id: str) -> dict:
    return repository.update_reminder(reminder_id, status="fired")


def cancel(item_id: str) -> dict:
    data = repository.snapshot()
    schedule = next((item for item in data["schedules"] if item["id"] == item_id), None)
    if schedule and schedule.get("status") == "active_calendar" and schedule.get("calendar_event_id"):
        google_calendar.delete_event(schedule["calendar_event_id"])
    return repository.cancel(item_id)


def _occurrences(schedule: dict, now: datetime) -> list[datetime]:
    zone = ZoneInfo(schedule.get("timezone") or get_secret("MISA_TIMEZONE", "Asia/Kolkata"))
    local_now = now.astimezone(zone)
    hour, minute = (int(part) for part in schedule["time"].split(":"))
    first = date.fromisoformat(schedule["start_date"])
    if schedule["recurrence"] == "once":
        return [datetime.combine(first, time(hour, minute), zone)]
    first_day = max(first, local_now.date() - timedelta(days=8))
    last_day = local_now.date() + timedelta(days=8)
    rows = []
    current = first_day
    while current <= last_day:
        allowed = (
            schedule["recurrence"] == "once" and current == first
            or schedule["recurrence"] == "daily"
            or schedule["recurrence"] == "weekdays" and current.weekday() < 5
            or schedule["recurrence"] == "weekly" and current.strftime("%a").upper()[:2] in schedule.get("days", [])
        )
        if allowed:
            rows.append(datetime.combine(current, time(hour, minute), zone))
        current += timedelta(days=1)
    return rows


def due_notifications(now: datetime | None = None) -> list[dict]:
    """Claim due local notifications once and persist state before publishing."""
    now = now or datetime.now().astimezone()
    due = []
    with repository._lock:
        data = repository._load()
        changed = False
        for reminder in data["reminders"]:
            if reminder.get("status") != "active_local":
                continue
            zone = ZoneInfo(reminder.get("timezone") or get_secret("MISA_TIMEZONE", "Asia/Kolkata"))
            due_at = datetime.fromisoformat(reminder["due_at"]).astimezone(zone)
            notify_at = due_at - timedelta(minutes=reminder.get("advance_minutes", 0))
            if now.astimezone(zone) >= notify_at:
                reminder["status"] = "fired"
                reminder["last_notified_at"] = now.isoformat()
                due.append({"id": reminder["id"], "kind": "reminder", "title": reminder["title"],
                            "message": f"Reminder: {reminder['title']} (due {due_at.strftime('%I:%M %p').lstrip('0')})."})
                changed = True
        for schedule in data["schedules"]:
            if schedule.get("status") != "active_local":
                continue
            zone = ZoneInfo(schedule.get("timezone") or get_secret("MISA_TIMEZONE", "Asia/Kolkata"))
            candidates = [instant for instant in _occurrences(schedule, now)
                          if instant - timedelta(minutes=schedule.get("advance_minutes", 0)) <= now.astimezone(zone)]
            if not candidates:
                continue
            occurrence = max(candidates)
            key = occurrence.isoformat()
            if key <= schedule.get("last_notified_occurrence", ""):
                continue
            schedule["last_notified_occurrence"] = key
            if schedule["recurrence"] == "once":
                schedule["status"] = "fired"
            due.append({"id": schedule["id"], "kind": "schedule", "title": schedule["title"],
                        "message": f"Schedule reminder: {schedule['title']} at {occurrence.strftime('%I:%M %p').lstrip('0')}."})
            changed = True
        if changed:
            repository._save(data)
    return due
