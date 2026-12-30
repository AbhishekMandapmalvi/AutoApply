"""SQLite connection and timestamp helpers for the new stores (SAD 5.1)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path


@contextmanager
def connect(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Row factory, WAL, busy_timeout=5000, foreign_keys=ON, secure_delete=ON.
    Commits on success, rolls back on error, always closes. Use this in every new store."""
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA secure_delete=ON")  # deleted personal data is overwritten
        with conn:
            yield conn
    finally:
        conn.close()


def utcnow() -> str:
    """'YYYY-MM-DDTHH:MM:SSZ'."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
