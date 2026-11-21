"""The ``get_schema`` tool and the column access policy that the SQL guard enforces."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict

from tools.errors import NotFoundError
from tools.evidence import evidence_id

# Internal metadata is not analysis data.
DENIED_TABLES = frozenset({"column_metadata"})
# Free text is never readable: it is untrusted (it can carry prompt injections) and may hold personal details.
# order_reviews holds real customer comments in the Olist data; orders.notes is the synthetic test fixture's
# planted-injection column.
DENIED_COLUMNS = frozenset(
    {
        ("order_reviews", "review_comment_title"),
        ("order_reviews", "review_comment_message"),
        ("orders", "notes"),
    }
)


@dataclass(frozen=True)
class ColumnPolicy:
    """Which tables and columns queries may read, loaded from ``column_metadata``."""

    columns_by_table: dict[str, frozenset[str]]
    pii_columns: frozenset[tuple[str, str]]

    def is_allowed(self, table: str, column: str) -> bool:
        if (table, column) in self.pii_columns or (table, column) in DENIED_COLUMNS:
            return False
        return column in self.columns_by_table.get(table, frozenset())


def load_column_policy(connection: sqlite3.Connection) -> ColumnPolicy:
    rows = connection.execute("SELECT table_name, column_name, is_pii FROM column_metadata").fetchall()
    columns: dict[str, set[str]] = {}
    pii: set[tuple[str, str]] = set()
    for table, column, is_pii in rows:
        table, column = table.lower(), column.lower()
        if table in DENIED_TABLES:
            continue
        columns.setdefault(table, set()).add(column)
        if is_pii:
            pii.add((table, column))
    return ColumnPolicy(
        columns_by_table={table: frozenset(names) for table, names in columns.items()},
        pii_columns=frozenset(pii),
    )


class SchemaRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table: str | None = None


class ColumnInfo(BaseModel):
    name: str
    is_pii: bool
    readable: bool


class TableInfo(BaseModel):
    name: str
    columns: list[ColumnInfo]


class SchemaResult(BaseModel):
    evidence_id: str
    tables: list[TableInfo]


def get_schema(connection: sqlite3.Connection, request: SchemaRequest) -> SchemaResult:
    """List tables and columns, with PII flags and whether queries may read each column."""
    policy = load_column_policy(connection)
    wanted = request.table.lower() if request.table else None
    if wanted is not None and wanted not in policy.columns_by_table:
        raise NotFoundError(f"Unknown table: {request.table}")
    names = [wanted] if wanted else sorted(policy.columns_by_table)
    tables = [
        TableInfo(
            name=name,
            columns=[
                ColumnInfo(
                    name=column,
                    is_pii=(name, column) in policy.pii_columns,
                    readable=policy.is_allowed(name, column),
                )
                for column in sorted(policy.columns_by_table[name])
            ],
        )
        for name in names
    ]
    return SchemaResult(evidence_id=evidence_id("get_schema", request.model_dump()), tables=tables)
