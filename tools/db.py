"""Read-only SQLite access for deterministic InsightPilot tools."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Iterable

DEFAULT_QUERY_TIMEOUT_SECONDS = 5.0


def open_readonly_database(
    db_path: str | Path,
    timeout: float = DEFAULT_QUERY_TIMEOUT_SECONDS,
) -> sqlite3.Connection:
    """Open an existing SQLite database in read-only mode.

    The URI flag prevents SQLite from creating or modifying the database file.
    ``query_only`` provides a second database-level guard against write
    statements after the connection has opened.
    """
    path = Path(db_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"SQLite database does not exist: {path}")
    uri = f"file:{path.as_posix()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=timeout)
    connection.execute("PRAGMA query_only = ON")
    connection.row_factory = sqlite3.Row
    return connection


def execute_readonly(
    connection: sqlite3.Connection,
    sql: str,
    parameters: Iterable[Any] = (),
) -> list[sqlite3.Row]:
    """Execute a query on a read-only connection and return its rows."""
    cursor = connection.execute(sql, tuple(parameters))
    return cursor.fetchall()
