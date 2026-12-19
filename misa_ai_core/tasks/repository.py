"""Small, atomic JSON store for projects, milestones, task plans, and tasks."""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from datetime import date, datetime
from pathlib import Path
from threading import RLock

from ..config.settings import BASE_DIR

TASKS_PATH = BASE_DIR / "memory" / "tasks.json"
_lock = RLock()
PRIORITIES = {"low", "medium", "high", "urgent"}
STATUSES = {"todo", "in_progress", "done", "cancelled"}


def _empty() -> dict:
    return {"projects": [], "milestones": [], "tasks": [], "plans": []}


def _load(path: Path | None = None) -> dict:
    path = path or TASKS_PATH
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(value, dict):
            base = _empty()
            for key in base:
                if isinstance(value.get(key), list):
                    base[key] = value[key]
            return base
    except (OSError, json.JSONDecodeError):
        pass
    return _empty()


def _save(data: dict, path: Path | None = None) -> None:
    path = path or TASKS_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=".tasks-", dir=path.parent)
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


def _text(value, field: str, limit: int = 500, required: bool = False) -> str:
    result = str(value or "").strip()
    if required and not result:
        raise ValueError(f"{field} is required")
    if len(result) > limit:
        raise ValueError(f"{field} is too long (maximum {limit} characters)")
    return result


def draft_plan(objective: str, tasks: list[dict], project: str = "") -> dict:
    """Save an unapproved plan proposal; drafts never create active tasks."""
    objective = _text(objective, "objective", 1000, True)
    project = _text(project, "project", 120, False) or objective[:100]
    if not isinstance(tasks, list) or not tasks or len(tasks) > 50:
        raise ValueError("A plan must contain between 1 and 50 tasks")
    normalized = []
    for row in tasks:
        if not isinstance(row, dict):
            raise ValueError("Each planned task must be an object")
        title = _text(row.get("title"), "task title", 200, True)
        priority = str(row.get("priority", "medium")).lower()
        if priority not in PRIORITIES:
            raise ValueError("Priority must be low, medium, high, or urgent")
        estimate = int(row.get("estimate_minutes", 60))
        if not 5 <= estimate <= 10080:
            raise ValueError("Task estimate must be between 5 and 10080 minutes")
        due = _text(row.get("due_date"), "due date", 10)
        if due:
            date.fromisoformat(due)
        scheduled_start = _text(row.get("scheduled_start"), "scheduled start", 40, True)
        scheduled_end = _text(row.get("scheduled_end"), "scheduled end", 40, True)
        start_time = datetime.fromisoformat(scheduled_start)
        end_time = datetime.fromisoformat(scheduled_end)
        if start_time.tzinfo is None or end_time.tzinfo is None:
            raise ValueError("Planned calendar times must include an explicit timezone offset")
        if end_time <= start_time:
            raise ValueError("Planned calendar end must be after its start")
        if (end_time - start_time).total_seconds() > estimate * 60 * 1.25:
            raise ValueError("Planned calendar slot is much longer than the estimated task time")
        normalized.append({
            "title": title,
            "description": _text(row.get("description"), "description", 1200),
            "priority": priority,
            "estimate_minutes": estimate,
            "due_date": due,
            "dependencies": [str(x)[:200] for x in row.get("dependencies", []) if str(x).strip()][:10],
            "milestone": _text(row.get("milestone"), "milestone", 120),
            "scheduled_start": start_time.isoformat(),
            "scheduled_end": end_time.isoformat(),
        })
    slots = sorted((datetime.fromisoformat(t["scheduled_start"]), datetime.fromisoformat(t["scheduled_end"])) for t in normalized)
    if any(slots[index][0] < slots[index - 1][1] for index in range(1, len(slots))):
        raise ValueError("Proposed tasks cannot overlap each other")
    by_title = {task["title"].casefold(): task for task in normalized}
    if len(by_title) != len(normalized):
        raise ValueError("Planned task titles must be unique")
    for task in normalized:
        for dependency in task["dependencies"]:
            prior = by_title.get(dependency.casefold())
            if prior and datetime.fromisoformat(task["scheduled_start"]) < datetime.fromisoformat(prior["scheduled_end"]):
                raise ValueError(f"Schedule '{task['title']}' after its dependency '{dependency}'")
    visiting, visited = set(), set()

    def visit(title):
        if title in visiting:
            raise ValueError("Planned task dependencies cannot contain a cycle")
        if title in visited:
            return
        visiting.add(title)
        for dependency in by_title[title]["dependencies"]:
            key = dependency.casefold()
            if key in by_title:
                visit(key)
        visiting.remove(title)
        visited.add(title)

    for title in by_title:
        visit(title)
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    plan = {"id": uuid.uuid4().hex[:12], "objective": objective,
            "project": project, "status": "draft", "tasks": normalized,
            "created_at": now}
    with _lock:
        data = _load()
        data["plans"].append(plan)
        _save(data)
    return plan


def approve_plan(plan_id: str, calendar_event_ids: list[str] | None = None) -> dict:
    """Activate a draft plan by saving its project, milestones, and task records."""
    with _lock:
        data = _load()
        plan = next((p for p in data["plans"] if p["id"] == plan_id), None)
        if not plan:
            raise ValueError("Plan was not found")
        if plan["status"] != "draft":
            raise ValueError("Plan is not awaiting approval")
        project_id = uuid.uuid4().hex[:12]
        project = {"id": project_id, "name": plan["project"],
                   "objective": plan["objective"], "status": "active",
                   "created_at": datetime.now().astimezone().isoformat(timespec="seconds")}
        data["projects"].append(project)
        milestone_ids: dict[str, str] = {}
        for index, planned in enumerate(plan["tasks"]):
            label = planned.get("milestone") or "General"
            if label not in milestone_ids:
                milestone_id = uuid.uuid4().hex[:12]
                milestone_ids[label] = milestone_id
                data["milestones"].append({"id": milestone_id, "project_id": project_id,
                                             "title": label, "status": "active"})
            data["tasks"].append({
                "id": uuid.uuid4().hex[:12], "project_id": project_id,
                "milestone_id": milestone_ids[label], "title": planned["title"],
                "description": planned["description"], "priority": planned["priority"],
                "status": "todo", "due_date": planned["due_date"],
                "estimate_minutes": planned["estimate_minutes"],
                "dependencies": planned["dependencies"],
                "calendar_event_id": (calendar_event_ids[index]
                    if calendar_event_ids and index < len(calendar_event_ids) else ""),
                "scheduled_start": planned["scheduled_start"],
                "scheduled_end": planned["scheduled_end"],
                "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            })
        plan["status"] = "approved"
        plan["project_id"] = project_id
        _save(data)
        return {"project": project, "tasks": [t for t in data["tasks"] if t["project_id"] == project_id]}


def create_task(title: str, description: str = "", project: str = "", priority: str = "medium",
                due_date: str = "", estimate_minutes: int = 60, dependencies: list | None = None) -> dict:
    title = _text(title, "title", 200, True)
    priority = str(priority or "medium").lower()
    if priority not in PRIORITIES:
        raise ValueError("Priority must be low, medium, high, or urgent")
    estimate_minutes = int(estimate_minutes)
    if not 5 <= estimate_minutes <= 10080:
        raise ValueError("Estimate must be between 5 and 10080 minutes")
    due_date = _text(due_date, "due date", 10)
    if due_date:
        date.fromisoformat(due_date)
    with _lock:
        data = _load()
        project_obj = None
        if project:
            project_obj = next((p for p in data["projects"] if p["name"].casefold() == project.casefold()), None)
            if project_obj is None:
                project_obj = {"id": uuid.uuid4().hex[:12], "name": _text(project, "project", 120),
                               "objective": "", "status": "active"}
                data["projects"].append(project_obj)
        task = {"id": uuid.uuid4().hex[:12], "project_id": project_obj["id"] if project_obj else "",
                "milestone_id": "", "title": title, "description": _text(description, "description", 1200),
                "priority": priority, "status": "todo", "due_date": due_date,
                "estimate_minutes": estimate_minutes, "dependencies": list(dependencies or [])[:10],
                "calendar_event_id": "", "created_at": datetime.now().astimezone().isoformat(timespec="seconds")}
        data["tasks"].append(task)
        _save(data)
        return task


def update_task(task_id: str, **updates) -> dict:
    allowed = {"title", "description", "priority", "status", "due_date", "estimate_minutes", "dependencies", "calendar_event_id", "scheduled_start", "scheduled_end"}
    with _lock:
        data = _load()
        task = next((t for t in data["tasks"] if t["id"] == task_id), None)
        if task is None:
            raise ValueError("Task was not found")
        for key, value in updates.items():
            if key not in allowed or value is None:
                continue
            if key == "title":
                task[key] = _text(value, key, 200, True)
            elif key == "description":
                task[key] = _text(value, key, 1200)
            elif key == "priority":
                value = str(value).lower()
                if value not in PRIORITIES:
                    raise ValueError("Priority must be low, medium, high, or urgent")
                task[key] = value
            elif key == "status":
                value = str(value).lower()
                if value not in STATUSES:
                    raise ValueError("Invalid task status")
                task[key] = value
            elif key == "due_date":
                value = _text(value, key, 10)
                if value:
                    date.fromisoformat(value)
                task[key] = value
            elif key == "estimate_minutes":
                value = int(value)
                if not 5 <= value <= 10080:
                    raise ValueError("Estimate must be between 5 and 10080 minutes")
                task[key] = value
            elif key == "dependencies":
                task[key] = list(value)[:10]
            elif key == "calendar_event_id":
                task[key] = _text(value, key, 256)
            elif key in {"scheduled_start", "scheduled_end"}:
                parsed = datetime.fromisoformat(_text(value, key, 40, True))
                if parsed.tzinfo is None:
                    raise ValueError("Scheduled task times must include a timezone offset")
                task[key] = parsed.isoformat()
        if task.get("scheduled_start") and task.get("scheduled_end"):
            if datetime.fromisoformat(task["scheduled_end"]) <= datetime.fromisoformat(task["scheduled_start"]):
                raise ValueError("Scheduled task end must be after its start")
        if task.get("status") == "done":
            for dependency in task.get("dependencies", []):
                prior = next((row for row in data["tasks"]
                    if row["id"] == dependency or row["title"].casefold() == str(dependency).casefold()), None)
                if prior is None or prior.get("status") != "done":
                    raise ValueError(f"Complete dependency first: {dependency}")
        task["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        if task.get("milestone_id"):
            members = [row for row in data["tasks"] if row.get("milestone_id") == task["milestone_id"]]
            milestone = next((row for row in data["milestones"] if row["id"] == task["milestone_id"]), None)
            if milestone:
                milestone["status"] = "done" if members and all(row.get("status") in {"done", "cancelled"} for row in members) else "active"
        _save(data)
        return task


def delete_task(task_id: str) -> bool:
    with _lock:
        data = _load()
        removed = next((t for t in data["tasks"] if t["id"] == task_id), None)
        prior = len(data["tasks"])
        data["tasks"] = [t for t in data["tasks"] if t["id"] != task_id]
        if len(data["tasks"]) == prior:
            raise ValueError("Task was not found")
        for task in data["tasks"]:
            task["dependencies"] = [d for d in task.get("dependencies", [])
                if d != task_id and (removed is None or str(d).casefold() != removed["title"].casefold())]
        _save(data)
        return True


def delete_plan(plan_id: str) -> bool:
    with _lock:
        data = _load()
        plan = next((p for p in data["plans"] if p["id"] == plan_id), None)
        if plan is None or plan["status"] != "draft":
            raise ValueError("Draft plan was not found")
        data["plans"] = [p for p in data["plans"] if p["id"] != plan_id]
        _save(data)
    return True


def get_plan(plan_id: str) -> dict:
    with _lock:
        plan = next((p for p in _load()["plans"] if p["id"] == plan_id), None)
        if plan is None or plan["status"] != "draft":
            raise ValueError("Draft plan was not found")
        return plan


def attach_calendar_event(task_id: str, event_id: str) -> dict:
    return update_task(task_id, calendar_event_id=event_id)


def report() -> dict:
    data = snapshot()
    from zoneinfo import ZoneInfo

    from ..config.settings import get_secret

    today = datetime.now(ZoneInfo(get_secret("MISA_TIMEZONE", "Asia/Kolkata"))).date().isoformat()
    tasks = data["tasks"]
    pending = [t for t in tasks if t["status"] not in {"done", "cancelled"}]
    return {"total": len(tasks), "completed": sum(t["status"] == "done" for t in tasks),
            "pending": len(pending), "overdue": [t for t in pending if t.get("due_date") and t["due_date"] < today],
            "high_priority": [t for t in pending if t.get("priority") in {"high", "urgent"}],
            "projects": data["projects"], "draft_plans": [p for p in data["plans"] if p["status"] == "draft"]}
