"""Persistent, credential-free records for Misa's tool and agent actions."""

from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timezone

from ..config.settings import BASE_DIR

DB_PATH = BASE_DIR / "runtime" / "agent_tasks.sqlite3"


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=5000")
    connection.execute("""
        CREATE TABLE IF NOT EXISTS task_runs (
            id TEXT PRIMARY KEY,
            agent TEXT NOT NULL,
            action TEXT NOT NULL,
            status TEXT NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            summary TEXT NOT NULL DEFAULT ''
        )
    """)
    return connection


def start(agent: str, action: str) -> str:
    """Record the start of one tool action without persisting its arguments."""
    task_id = uuid.uuid4().hex[:12]
    with _connect() as connection:
        connection.execute(
            "INSERT INTO task_runs (id, agent, action, status, started_at) VALUES (?, ?, ?, ?, ?)",
            (task_id, agent[:40], action[:80], "running", datetime.now(timezone.utc).isoformat()),
        )
    return task_id


def finish(task_id: str, status: str, summary: str) -> None:
    """Complete a trace with a short status-only summary."""
    allowed = {"completed", "failed", "waiting_approval", "cancelled"}
    if status not in allowed:
        status = "failed"
    with _connect() as connection:
        connection.execute(
            "UPDATE task_runs SET status=?, finished_at=?, summary=? WHERE id=?",
            (status, datetime.now(timezone.utc).isoformat(), summary[:240], task_id),
        )


def list_runs(limit: int = 30) -> list[dict]:
    """Return newest task records with no tool arguments or message bodies."""
    with _connect() as connection:
        rows = connection.execute(
            "SELECT id, agent, action, status, started_at, finished_at, summary "
            "FROM task_runs ORDER BY started_at DESC LIMIT ?",
            (max(1, min(int(limit), 100)),),
        ).fetchall()
    return [dict(row) for row in rows]


def get(task_id: str) -> dict | None:
    """Return one safe task record by ID."""
    with _connect() as connection:
        row = connection.execute(
            "SELECT id, agent, action, status, started_at, finished_at, summary "
            "FROM task_runs WHERE id=?", (str(task_id),),
        ).fetchone()
    return dict(row) if row else None
