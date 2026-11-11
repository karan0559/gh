"""C6: backing up and restoring app.db, and that the audit rows survive."""

from __future__ import annotations

import pytest

from agent.store import AppStore
from scripts.backup_app_db import BackupError, backup, check_database, main, restore


@pytest.fixture()
def store(tmp_path) -> AppStore:
    store = AppStore(tmp_path / "var" / "app.db")
    store.create_request("r-1", "What is net revenue?", "fixed_plan", "analyst")
    store.audit("analyst", "request_created", "r-1", detail={"question": "What is net revenue?"})
    store.audit("approver", "approval_approved", "r-1", "a-1", {"reason": "ok"})
    return store


def test_restore_brings_back_the_audit_rows_after_corruption(store, tmp_path):
    saved = tmp_path / "backups" / "app.db"
    assert backup(store.path, saved) == 2
    expected = store.list_audit()

    store.path.write_bytes(b"this file has been corrupted")
    assert restore(saved, store.path) == 2

    restored = AppStore(store.path)
    assert restored.list_audit() == expected
    assert restored.get_request("r-1")["question"] == "What is net revenue?"


def test_restore_keeps_the_previous_file(store, tmp_path):
    saved = tmp_path / "saved.db"
    backup(store.path, saved)
    store.audit("system", "after_the_backup")
    restore(saved, store.path)
    previous = store.path.with_name("app.db.pre-restore")
    assert check_database(previous) == 3
    assert check_database(store.path) == 2


def test_backup_never_overwrites(store, tmp_path):
    saved = tmp_path / "saved.db"
    saved.write_text("existing", encoding="utf-8")
    with pytest.raises(BackupError, match="already exists"):
        backup(store.path, saved)
    assert saved.read_text(encoding="utf-8") == "existing"


def test_a_bad_backup_is_refused_and_the_database_is_left_alone(store, tmp_path):
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"not a database, and long enough to be read as one" * 40)
    with pytest.raises(BackupError):
        restore(bad, store.path)
    assert check_database(store.path) == 2


def test_a_database_without_the_tables_is_refused(tmp_path):
    import sqlite3

    other = tmp_path / "other.db"
    connection = sqlite3.connect(other)
    connection.execute("CREATE TABLE unrelated (id INTEGER)")
    connection.commit()
    connection.close()
    with pytest.raises(BackupError, match="missing tables"):
        check_database(other)


def test_a_missing_file_is_refused(tmp_path):
    with pytest.raises(BackupError, match="does not exist"):
        check_database(tmp_path / "none.db")


def test_the_command_line_round_trip(store, tmp_path, capsys):
    saved = tmp_path / "cli.db"
    assert main(["backup", "--db", str(store.path), "--out", str(saved)]) == 0
    assert main(["restore", "--from", str(saved), "--db", str(store.path)]) == 0
    assert "2 audit rows" in capsys.readouterr().out
    assert main(["restore", "--from", str(tmp_path / "none.db"), "--db", str(store.path)]) == 1
