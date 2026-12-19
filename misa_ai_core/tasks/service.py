"""Cross-check and activate approved plans against live calendar availability."""

from datetime import datetime

from ..tools import google_calendar
from . import repository


def activate_plan(plan_id: str) -> dict:
    """Recheck every proposed slot, create idempotent event blocks, then activate tasks."""
    if not google_calendar.is_connected():
        raise ValueError("Connect Google Calendar before activating this scheduled plan.")
    plan = repository.get_plan(plan_id)
    created = []
    try:
        for index, planned in enumerate(plan["tasks"]):
            start = datetime.fromisoformat(planned["scheduled_start"])
            end = datetime.fromisoformat(planned["scheduled_end"])
            availability = google_calendar.check_availability(start, end)
            if not availability["available"]:
                raise ValueError(f"The proposed time for '{planned['title']}' now conflicts with an existing calendar event.")
            event = google_calendar.create_event(
                "Misa task: " + planned["title"], start, end,
                planned.get("description", ""), event_id=f"misa-plan-{plan_id}-{index}",
                reminder_minutes=15,
            )
            created.append((index, event["id"]))
        result = repository.approve_plan(plan_id, [event_id for _, event_id in created])
        return result
    except Exception:
        for _, event_id in reversed(created):
            try:
                google_calendar.delete_event(event_id)
            except Exception:
                pass
        raise


def update_task(task_id: str, changes: dict) -> dict:
    """Keep a task's Google event aligned when its title or reserved time changes."""
    data = repository.snapshot()
    task = next((row for row in data["tasks"] if row["id"] == task_id), None)
    if task is None:
        raise ValueError("Task was not found")
    event_id = task.get("calendar_event_id", "")
    schedule_changed = "scheduled_start" in changes or "scheduled_end" in changes
    if schedule_changed:
        if not changes.get("scheduled_start") or not changes.get("scheduled_end"):
            raise ValueError("Rescheduling a task requires both start and end times")
        start = datetime.fromisoformat(changes["scheduled_start"])
        end = datetime.fromisoformat(changes["scheduled_end"])
        if start.tzinfo is None or end.tzinfo is None or end <= start:
            raise ValueError("Task schedule needs valid timezone-aware start and end times")
        old_event = google_calendar.get_event(event_id) if event_id else None
        availability = google_calendar.check_availability(start, end)
        if old_event:
            old_start = old_event.get("start", {}).get("dateTime")
            old_end = old_event.get("end", {}).get("dateTime")
            if old_start and old_end:
                availability["busy"] = [item for item in availability["busy"]
                    if not (datetime.fromisoformat(item["start"]) == datetime.fromisoformat(old_start)
                            and datetime.fromisoformat(item["end"]) == datetime.fromisoformat(old_end))]
                availability["available"] = not availability["busy"]
        if not availability["available"]:
            raise ValueError("The selected task time conflicts with an existing calendar event")
        summary = "Misa task: " + changes.get("title", task["title"])
        if event_id:
            google_calendar.update_event(event_id, {"summary": summary,
                "start": {"dateTime": start.isoformat()}, "end": {"dateTime": end.isoformat()}})
        else:
            event = google_calendar.create_event(summary, start, end,
                changes.get("description", task.get("description", "")),
                event_id=f"misa-task-{task_id}")
            changes["calendar_event_id"] = event["id"]
    elif event_id and "title" in changes:
        google_calendar.update_event(event_id, {"summary": "Misa task: " + changes["title"]})
    return repository.update_task(task_id, **changes)
