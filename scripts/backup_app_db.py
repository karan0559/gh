"""Back up and restore ``app.db`` with SQLite's online backup API, which is safe while the service is running.

    python -m scripts.backup_app_db backup --db var/app.db --out backups/app-2026-11-11.db
    python -m scripts.backup_app_db restore --from backups/app-2026-11-11.db --db var/app.db

Stop the service before restoring. A restore checks the backup first and keeps the old file as ``<db>.pre-restore``.
"""

from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
from pathlib import Path

REQUIRED_TABLES = {"requests", "approvals", "audit", "mock_emails"}


class BackupError(Exception):
    """The source or the backup is missing or is not a healthy app.db."""


def check_database(path: Path) -> int:
    """Confirm a file is a healthy app.db and return its audit row count."""
    if not path.is_file():
        raise BackupError(f"{path} does not exist.")
    try:
        connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if integrity != "ok":
                raise BackupError(f"{path} failed its integrity check: {integrity}")
            if not REQUIRED_TABLES <= tables:
                raise BackupError(f"{path} is missing tables: {sorted(REQUIRED_TABLES - tables)}")
            return connection.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
        finally:
            connection.close()
    except sqlite3.DatabaseError as error:
        raise BackupError(f"{path} is not a usable database: {error}") from error


def _copy(source: Path, target: Path) -> None:
    source_connection = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True)
    target_connection = sqlite3.connect(target)
    try:
        source_connection.backup(target_connection)
    finally:
        target_connection.close()
        source_connection.close()


def backup(db: Path, out: Path) -> int:
    """Copy ``db`` to ``out``, which must not exist yet. Returns the audit row count of the backup."""
    check_database(db)
    if out.exists():
        raise BackupError(f"{out} already exists. Choose a new name.")
    out.parent.mkdir(parents=True, exist_ok=True)
    _copy(db, out)
    return check_database(out)


def restore(backup_path: Path, db: Path) -> int:
    """Replace ``db`` with a verified backup. Returns the audit row count after restoring."""
    check_database(backup_path)
    db.parent.mkdir(parents=True, exist_ok=True)
    if db.exists():
        shutil.copy2(db, db.with_name(db.name + ".pre-restore"))
        db.unlink()
    _copy(backup_path, db)
    return check_database(db)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Back up or restore app.db.")
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("backup")
    make.add_argument("--db", type=Path, default=Path("var/app.db"))
    make.add_argument("--out", type=Path, required=True)
    put = commands.add_parser("restore")
    put.add_argument("--from", dest="source", type=Path, required=True)
    put.add_argument("--db", type=Path, default=Path("var/app.db"))
    arguments = parser.parse_args(argv)
    try:
        if arguments.command == "backup":
            rows = backup(arguments.db, arguments.out)
            print(f"Backed up {arguments.db} to {arguments.out}: {rows} audit rows.")
        else:
            rows = restore(arguments.source, arguments.db)
            print(f"Restored {arguments.db} from {arguments.source}: {rows} audit rows.")
    except BackupError as error:
        print(f"Failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
