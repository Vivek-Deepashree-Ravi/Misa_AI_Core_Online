"""Test task planning persistence and Google Calendar conflict handling offline."""

import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from misa_ai_core.tasks import repository
from misa_ai_core.tasks.service import activate_plan
from misa_ai_core.tools import google_calendar


def planned_tasks():
    return [
        {"title": "Interview users", "milestone": "Research", "priority": "high",
         "estimate_minutes": 60, "due_date": "2030-01-10",
         "scheduled_start": "2030-01-02T10:00:00+05:30",
         "scheduled_end": "2030-01-02T11:00:00+05:30"},
        {"title": "Write findings", "milestone": "Research", "priority": "medium",
         "estimate_minutes": 60, "dependencies": ["Interview users"],
         "scheduled_start": "2030-01-03T10:00:00+05:30",
         "scheduled_end": "2030-01-03T11:00:00+05:30"},
    ]


class TaskRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "tasks.json"
        self.patch_path = patch.object(repository, "TASKS_PATH", self.path)
        self.patch_path.start()
        self.addCleanup(self.patch_path.stop)

    def test_draft_waits_for_approval_and_approval_creates_project_tasks(self):
        draft = repository.draft_plan("Launch a robotics company", planned_tasks(), "Robotics")
        self.assertEqual(draft["status"], "draft")
        self.assertEqual(repository.snapshot()["tasks"], [])

        activated = repository.approve_plan(draft["id"])
        self.assertEqual(activated["project"]["name"], "Robotics")
        self.assertEqual(len(activated["tasks"]), 2)
        self.assertEqual(len(repository.snapshot()["milestones"]), 1)

    def test_rejects_missing_timezone_overlapping_slots_and_invalid_priority(self):
        rows = planned_tasks()
        rows[0]["scheduled_start"] = "2030-01-02T10:00:00"
        with self.assertRaisesRegex(ValueError, "timezone"):
            repository.draft_plan("Objective", rows)
        rows = planned_tasks()
        rows[1]["scheduled_start"] = "2030-01-02T10:30:00+05:30"
        rows[1]["scheduled_end"] = "2030-01-02T11:30:00+05:30"
        with self.assertRaisesRegex(ValueError, "overlap"):
            repository.draft_plan("Objective", rows)
        with self.assertRaisesRegex(ValueError, "Priority"):
            repository.create_task("Task", priority="critical")

    def test_task_create_update_delete_and_report(self):
        task = repository.create_task("Prepare demo", project="Robotics", priority="urgent", due_date="2000-01-01")
        report = repository.report()
        self.assertEqual(report["overdue"][0]["id"], task["id"])
        changed = repository.update_task(task["id"], status="done", title="Demo ready")
        self.assertEqual(changed["status"], "done")
        self.assertTrue(repository.delete_task(task["id"]))
        self.assertEqual(repository.snapshot()["tasks"], [])

    def test_dependencies_block_completion_until_prerequisite_is_done(self):
        prerequisite = repository.create_task("Interview users", project="Robotics")
        follow_up = repository.create_task("Write findings", project="Robotics", dependencies=[prerequisite["title"]])
        with self.assertRaisesRegex(ValueError, "Complete dependency first"):
            repository.update_task(follow_up["id"], status="done")
        repository.update_task(prerequisite["id"], status="done")
        self.assertEqual(repository.update_task(follow_up["id"], status="done")["status"], "done")


class GoogleCalendarTests(unittest.TestCase):
    def test_availability_fails_closed_on_api_errors(self):
        start = datetime.fromisoformat("2030-01-02T10:00:00+05:30")
        end = datetime.fromisoformat("2030-01-02T11:00:00+05:30")
        with patch.object(google_calendar, "_api", return_value={"calendars": {"primary": {"busy": []}}}):
            self.assertTrue(google_calendar.check_availability(start, end)["available"])
        with patch.object(google_calendar, "_api", return_value={"calendars": {"primary": {"busy": [], "errors": [{"reason": "accessNotConfigured"}]}}}):
            with self.assertRaisesRegex(google_calendar.CalendarError, "could not be verified"):
                google_calendar.check_availability(start, end)

    def test_duplicate_scheduled_event_returns_existing_event(self):
        start = datetime.fromisoformat("2030-01-02T10:00:00+05:30")
        end = datetime.fromisoformat("2030-01-02T11:00:00+05:30")
        with patch.object(google_calendar, "_api", side_effect=[
            google_calendar.CalendarError("Calendar event already exists."),
            {"id": "existing", "summary": "Misa task"},
        ]) as api:
            event = google_calendar.create_event("Misa task", start, end, event_id="plan-1-task-1")
        self.assertEqual(event["id"], "existing")
        self.assertEqual(api.call_count, 2)

    def test_event_listing_paginates_and_omits_attendees_and_descriptions(self):
        first = {"items": [{"id": "one", "summary": "Focus", "description": "private",
                            "attendees": [{"email": "private@example.com"}],
                            "start": {"dateTime": "2030-01-02T10:00:00+05:30"},
                            "end": {"dateTime": "2030-01-02T11:00:00+05:30"}}],
                 "nextPageToken": "page-2"}
        second = {"items": [{"id": "two", "summary": "Review", "start": {"date": "2030-01-03"}}]}
        with patch.object(google_calendar, "_api", side_effect=[first, second]) as api:
            result = google_calendar.list_events(max_results=300)
        self.assertEqual([item["id"] for item in result["items"]], ["one", "two"])
        self.assertNotIn("description", result["items"][0])
        self.assertNotIn("attendees", result["items"][0])
        self.assertEqual(api.call_count, 2)

    def test_refresh_token_is_persisted_with_owner_only_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            token_path = Path(directory) / "google_calendar_token.json"
            response = SimpleNamespace(
                status_code=200,
                raise_for_status=lambda: None,
                json=lambda: {"access_token": "access", "expires_in": 3600},
            )
            with patch.object(google_calendar, "TOKEN_PATH", token_path), \
                 patch.object(google_calendar, "_client_id", return_value="client"), \
                 patch.object(google_calendar, "_read_token", return_value={"refresh_token": "refresh"}), \
                 patch.object(google_calendar.requests, "post", return_value=response):
                self.assertEqual(google_calendar._access_token(), "access")
            self.assertEqual(token_path.stat().st_mode & 0o777, 0o600)


class PlanActivationTests(unittest.TestCase):
    def test_approval_rechecks_calendar_then_creates_blocks(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tasks.json"
            with patch.object(repository, "TASKS_PATH", path), \
                 patch("misa_ai_core.tasks.service.google_calendar.is_connected", return_value=True), \
                 patch("misa_ai_core.tasks.service.google_calendar.check_availability", return_value={"available": True, "busy": []}) as check, \
                 patch("misa_ai_core.tasks.service.google_calendar.create_event", side_effect=lambda *args, **kwargs: {"id": kwargs["event_id"]}):
                draft = repository.draft_plan("Launch robotics company", planned_tasks(), "Robotics")
                approved = activate_plan(draft["id"])
            self.assertEqual(len(approved["tasks"]), 2)
            self.assertTrue(all(task["calendar_event_id"] for task in approved["tasks"]))
            self.assertEqual(check.call_count, 2)

    def test_new_calendar_conflict_keeps_plan_unapproved(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tasks.json"
            with patch.object(repository, "TASKS_PATH", path), \
                 patch("misa_ai_core.tasks.service.google_calendar.is_connected", return_value=True), \
                 patch("misa_ai_core.tasks.service.google_calendar.check_availability", return_value={"available": False, "busy": [{"start": "x", "end": "y"}]}):
                draft = repository.draft_plan("Launch robotics company", planned_tasks(), "Robotics")
                with self.assertRaisesRegex(ValueError, "conflicts"):
                    activate_plan(draft["id"])
                self.assertEqual(repository.snapshot()["plans"][0]["status"], "draft")
                self.assertEqual(repository.snapshot()["tasks"], [])

