"""Audit log in SQLite: one row per tool call, allowed or not.

The row is written before the call is forwarded and completed afterwards. If it
cannot be written, the gateway refuses the call. A row left as "started" means
the gateway stopped while the call was running.
"""

import sqlite3
import threading
from datetime import UTC, datetime
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    time TEXT NOT NULL,
    agent TEXT NOT NULL,
    tool TEXT NOT NULL,
    arguments TEXT NOT NULL,
    status TEXT NOT NULL,
    duration_ms INTEGER
);
CREATE INDEX IF NOT EXISTS calls_agent ON calls (agent, id);
CREATE INDEX IF NOT EXISTS calls_time ON calls (time);
"""


class AuditLog:
    def __init__(self, path: str):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, timeout=5)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)

    def write(self, agent: str, tool: str, arguments: str, status: str) -> int:
        with self._lock, self._db:
            cursor = self._db.execute(
                "INSERT INTO calls (time, agent, tool, arguments, status) VALUES (?, ?, ?, ?, ?)",
                (datetime.now(UTC).isoformat(timespec="milliseconds"), agent, tool, arguments, status),
            )
        return cursor.lastrowid

    def finish(self, row_id: int, status: str, duration_ms: int) -> None:
        with self._lock, self._db:
            self._db.execute(
                "UPDATE calls SET status = ?, duration_ms = ? WHERE id = ?",
                (status, duration_ms, row_id),
            )

    def recent(
        self, limit: int = 20, agent: str | None = None, status: str | None = None
    ) -> list[dict[str, Any]]:
        """Newest first."""
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM calls WHERE (?1 IS NULL OR agent = ?1) "
                "AND (?2 IS NULL OR status = ?2) ORDER BY id DESC LIMIT ?3",
                (agent, status, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def counts(self, since: str) -> list[dict[str, Any]]:
        """Calls per agent, tool and status since an ISO time."""
        with self._lock:
            rows = self._db.execute(
                "SELECT agent, tool, status, COUNT(*) AS calls FROM calls "
                "WHERE time >= ? GROUP BY agent, tool, status",
                (since,),
            ).fetchall()
        return [dict(row) for row in rows]

    def close(self) -> None:
        with self._lock:
            self._db.close()
