"""Shared helper: run titled SQL checks read-only and render them as Markdown, query beside result."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Check:
    title: str
    sql: str
    note: str = ""


def open_readonly(db_path: Path) -> sqlite3.Connection:
    if not db_path.is_file():
        raise FileNotFoundError(f"{db_path} not found. Run: python scripts/load_real_data.py")
    return sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)


def format_value(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, float):
        return f"{value:,.4f}".rstrip("0").rstrip(".") if abs(value) < 1000 else f"{value:,.2f}"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value).replace("|", "\\|")


def run_check(connection: sqlite3.Connection, check: Check) -> tuple[list[str], list[tuple[Any, ...]]]:
    cursor = connection.execute(check.sql)
    return [column[0] for column in cursor.description], cursor.fetchall()


def render_check(connection: sqlite3.Connection, check: Check, max_rows: int = 60) -> str:
    headers, rows = run_check(connection, check)
    lines = [f"### {check.title}", ""]
    if check.note:
        lines += [check.note, ""]
    lines += ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(format_value(value) for value in row) + " |" for row in rows[:max_rows]]
    if len(rows) > max_rows:
        lines.append(f"\n{len(rows) - max_rows} more rows not shown.")
    sql = "\n".join(line.rstrip() for line in check.sql.strip().splitlines())
    lines += ["", "<details><summary>SQL</summary>", "", "```sql", sql, "```", "", "</details>", ""]
    return "\n".join(lines)
