"""Test durable reminders, recurring schedules, and honest alarm/calendar states."""

import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

from misa_ai_core.scheduling import repository, service
from misa_ai_core.tools.google_calendar import create_recurring_event
from misa_ai_core.tools.registry import build_registry


class SchedulingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "schedules.json"
        self.storage_patch = patch.object(repository, "SCHEDULES_PATH", self.path)
        self.storage_patch.start()
        self.addCleanup(self.storage_patch.stop)

    def test_personal_reminder_fires_once_at_advance_time(self):
        reminder = repository.create_reminder(
            "Take medication", "2030-03-01T06:00:00", 30, "Asia/Kolkata"
        )
        now = datetime.fromisoformat("2030-03-01T05:30:00+05:30")
        due = service.due_notifications(now)
        self.assertEqual(len(due), 1)
        self.assertIn("Take medication", due[0]["message"])
        self.assertEqual(repository.snapshot()["reminders"][0]["status"], "fired")
        self.assertEqual(service.due_notifications(now), [])

    def test_recurring_local_schedule_persists_and_repeats(self):
        schedule = repository.create_schedule(
            "Gym", "06:00", "daily", "2030-03-01", timezone="Asia/Kolkata",
            advance_minutes=15, destination="local", status="active_local",
        )
        first = service.due_notifications(datetime.fromisoformat("2030-03-01T05:45:00+05:30"))
        second = service.due_notifications(datetime.fromisoformat("2030-03-02T05:45:00+05:30"))
        self.assertEqual(first[0]["id"], schedule["id"])
        self.assertEqual(second[0]["id"], schedule["id"])
        self.assertEqual(repository.snapshot()["schedules"][0]["status"], "active_local")

    def test_disconnected_calendar_saves_pending_without_delivering(self):
        with patch.object(service.google_calendar, "is_connected", return_value=False):
            result = service.create_schedule(
                "Office", "10:00", "weekdays", "2030-03-01",
                destination="calendar", advance_minutes=30,
            )
        self.assertEqual(result["status"], "pending_calendar")
        self.assertIn("not active", result["message"])
        self.assertEqual(service.due_notifications(datetime.fromisoformat("2030-03-01T09:30:00+05:30")), [])

    def test_owner_can_explicitly_activate_pending_plan_locally(self):
        pending = repository.create_schedule("Office", "10:00", "weekdays", "2030-03-01")
        activated = service.activate_local(pending["id"])
        self.assertEqual(activated["status"], "active_local")
        self.assertEqual(activated["destination"], "local")

    def test_pending_calendar_sync_requires_duration_and_confirms_api_success(self):
        pending = repository.create_schedule("Gym", "06:00", "daily", "2030-03-01")
        with patch.object(service.google_calendar, "is_connected", return_value=True), \
             patch.object(service, "_calendar_event", return_value={"id": "calendar-event"}):
            with self.assertRaisesRegex(ValueError, "duration"):
                service.sync_calendar(pending["id"])
            active = service.sync_calendar(pending["id"], 60)
        self.assertEqual(active["status"], "active_calendar")
        self.assertEqual(active["schedule"]["calendar_event_id"], "calendar-event")


class AlarmAndCalendarTests(unittest.IsolatedAsyncioTestCase):
    async def test_device_alarm_reports_unsupported_without_claiming_success(self):
        registry = build_registry(object())
        result = await registry.get("schedule_management").handler({"action": "device_alarm"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "unsupported")
        self.assertIn("No phone or device alarm was created", result["error"])

    def test_google_recurring_event_contains_recurrence_timezone_and_advance(self):
        start = datetime.fromisoformat("2030-03-01T06:00:00+05:30")
        end = datetime.fromisoformat("2030-03-01T07:00:00+05:30")
        with patch("misa_ai_core.tools.google_calendar._api", return_value={"id": "event"}) as api:
            result = create_recurring_event(
                "Gym", start, end, "RRULE:FREQ=DAILY", "Asia/Kolkata",
                "routine-gym", reminder_minutes=30,
            )
        body = api.call_args.kwargs["json"]
        self.assertEqual(result["id"], "event")
        self.assertEqual(body["recurrence"], ["RRULE:FREQ=DAILY"])
        self.assertEqual(body["start"]["timeZone"], "Asia/Kolkata")
        self.assertEqual(body["reminders"]["overrides"][0]["minutes"], 30)

