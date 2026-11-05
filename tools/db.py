"""Read-only SQLite access for deterministic InsightPilot tools."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any, Iterable

from tools.errors import QueryTimeoutError

DEFAULT_QUERY_TIMEOUT_SECONDS = 5.0
DEFAULT_EXECUTION_TIMEOUT_SECONDS = 5.0
PROGRESS_CHECK_INTERVAL_OPS = 20_000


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


def fetch_with_timeout(
    connection: sqlite3.Connection,
    sql: str,
    parameters: Iterable[Any] = (),
    timeout_seconds: float = DEFAULT_EXECUTION_TIMEOUT_SECONDS,
) -> tuple[list[str], list[Any]]:
    """Run a query, stopping it at the deadline, and return its column names and rows.

    SQLite calls the progress handler while the query runs, so this stops a slow query
    itself. The connection's ``timeout`` setting only covers waiting for a lock.
    """
    deadline = time.monotonic() + timeout_seconds
    connection.set_progress_handler(lambda: time.monotonic() > deadline, PROGRESS_CHECK_INTERVAL_OPS)
    try:
        cursor = connection.execute(sql, tuple(parameters))
        rows = cursor.fetchall()
        return [column[0] for column in cursor.description or ()], rows
    except sqlite3.OperationalError as error:
        if "interrupted" in str(error):
            raise QueryTimeoutError(f"Query stopped after {timeout_seconds} s.") from error
        raise
    finally:
        connection.set_progress_handler(None, 0)
