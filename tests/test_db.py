"""Tests for the read-only SQLite helper."""

from __future__ import annotations

import sqlite3

import pytest

from tools.db import execute_readonly, open_readonly_database


def _create_database(path) -> None:
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE facts (value INTEGER NOT NULL)")
    connection.execute("INSERT INTO facts(value) VALUES (42)")
    connection.commit()
    connection.close()


def test_open_readonly_database_reads_rows(tmp_path):
    db_path = tmp_path / "facts.db"
    _create_database(db_path)

    connection = open_readonly_database(db_path)
    try:
        rows = execute_readonly(connection, "SELECT value FROM facts")
        assert [row["value"] for row in rows] == [42]
        assert connection.execute("PRAGMA query_only").fetchone()[0] == 1
    finally:
        connection.close()


def test_open_readonly_database_rejects_writes(tmp_path):
    db_path = tmp_path / "facts.db"
    _create_database(db_path)

    connection = open_readonly_database(db_path)
    try:
        with pytest.raises(sqlite3.OperationalError, match="readonly|read-only"):
            connection.execute("INSERT INTO facts(value) VALUES (99)")
    finally:
        connection.close()


def test_open_readonly_database_rejects_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError, match="does not exist"):
        open_readonly_database(tmp_path / "missing.db")


def test_open_readonly_database_does_not_create_file(tmp_path):
    db_path = tmp_path / "not-created.db"
    with pytest.raises(FileNotFoundError):
        open_readonly_database(db_path)
    assert not db_path.exists()
