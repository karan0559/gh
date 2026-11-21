"""Load the Olist Brazilian E-Commerce CSVs into a local SQLite database, from scratch.

    python scripts/load_real_data.py [--raw dataset] [--db data/olist.db]

Raw tables keep every source row and every source column, so nothing is dropped silently. Blank cells become
NULL, numbers are parsed, and any cell that does not parse is stored as NULL and counted in `load_manifest`.
Cleaning is not done here: `order_facts` adds flags (see docs/DATA_DECISIONS.md) and keeps every order.
The database is built in a temporary file and moved into place only when the whole load succeeded.
Standard library only.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import os
import sqlite3
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RAW = ROOT / "dataset"
DEFAULT_DB = ROOT / "data" / "olist.db"
DATASET_URL = "https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce"
csv.field_size_limit(10_000_000)


@dataclass(frozen=True)
class Column:
    name: str
    kind: str = "TEXT"  # TEXT, INTEGER or REAL
    source: str = ""  # source header when it differs from name (the source misspells "length")

    @property
    def header(self) -> str:
        return self.source or self.name


@dataclass(frozen=True)
class Table:
    name: str
    file: str
    columns: tuple[Column, ...]
    indexes: tuple[str, ...] = ()


def _text(*names: str) -> tuple[Column, ...]:
    return tuple(Column(name) for name in names)


TABLES: tuple[Table, ...] = (
    Table(
        "orders",
        "olist_orders_dataset.csv",
        _text(
            "order_id",
            "customer_id",
            "order_status",
            "order_purchase_timestamp",
            "order_approved_at",
            "order_delivered_carrier_date",
            "order_delivered_customer_date",
            "order_estimated_delivery_date",
        ),
        ("order_id", "customer_id", "order_purchase_timestamp"),
    ),
    Table(
        "order_items",
        "olist_order_items_dataset.csv",
        (
            Column("order_id"),
            Column("order_item_id", "INTEGER"),
            Column("product_id"),
            Column("seller_id"),
            Column("shipping_limit_date"),
            Column("price", "REAL"),
            Column("freight_value", "REAL"),
        ),
        ("order_id", "seller_id", "product_id"),
    ),
    Table(
        "order_payments",
        "olist_order_payments_dataset.csv",
        (
            Column("order_id"),
            Column("payment_sequential", "INTEGER"),
            Column("payment_type"),
            Column("payment_installments", "INTEGER"),
            Column("payment_value", "REAL"),
        ),
        ("order_id",),
    ),
    Table(
        "order_reviews",
        "olist_order_reviews_dataset.csv",
        (
            Column("review_id"),
            Column("order_id"),
            Column("review_score", "INTEGER"),
            Column("review_comment_title"),
            Column("review_comment_message"),
            Column("review_creation_date"),
            Column("review_answer_timestamp"),
        ),
        ("order_id", "review_id"),
    ),
    Table(
        "customers",
        "olist_customers_dataset.csv",
        _text("customer_id", "customer_unique_id", "customer_zip_code_prefix", "customer_city", "customer_state"),
        ("customer_id", "customer_unique_id"),
    ),
    Table(
        "sellers",
        "olist_sellers_dataset.csv",
        _text("seller_id", "seller_zip_code_prefix", "seller_city", "seller_state"),
        ("seller_id",),
    ),
    Table(
        "products",
        "olist_products_dataset.csv",
        (
            Column("product_id"),
            Column("product_category_name"),
            Column("product_name_length", "INTEGER", "product_name_lenght"),
            Column("product_description_length", "INTEGER", "product_description_lenght"),
            Column("product_photos_qty", "INTEGER"),
            Column("product_weight_g", "INTEGER"),
            Column("product_length_cm", "INTEGER"),
            Column("product_height_cm", "INTEGER"),
            Column("product_width_cm", "INTEGER"),
        ),
        ("product_id",),
    ),
    Table(
        "category_translation",
        "product_category_name_translation.csv",
        _text("product_category_name", "product_category_name_english"),
    ),
    Table(
        "geolocation",
        "olist_geolocation_dataset.csv",
        (
            Column("geolocation_zip_code_prefix"),
            Column("geolocation_lat", "REAL"),
            Column("geolocation_lng", "REAL"),
            Column("geolocation_city"),
            Column("geolocation_state"),
        ),
        ("geolocation_zip_code_prefix",),
    ),
)

MANIFEST_SQL = """
CREATE TABLE load_manifest (
    table_name TEXT PRIMARY KEY, source_file TEXT NOT NULL, sha256 TEXT NOT NULL,
    rows_loaded INTEGER NOT NULL, unparsed_cells INTEGER NOT NULL, loaded_at TEXT NOT NULL
)"""
BATCH_ROWS = 20_000


def parse_cell(value: str, kind: str) -> tuple[object, bool]:
    """Return (value, ok). Blank cells are NULL and count as parsed; unparsable numbers are NULL and not ok."""
    text = value.strip()
    if text == "":
        return None, True
    if kind == "TEXT":
        return value, True
    try:
        number = float(text)
    except ValueError:
        return None, False
    if kind == "INTEGER":
        return (int(number), True) if number.is_integer() else (None, False)
    return number, True


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_table(connection: sqlite3.Connection, table: Table) -> None:
    columns = ", ".join(f"{column.name} {column.kind}" for column in table.columns)
    connection.execute(f"CREATE TABLE {table.name} ({columns})")


def load_table(connection: sqlite3.Connection, table: Table, path: Path) -> tuple[int, int]:
    """Insert every data row of one CSV. Returns (rows, unparsed cells)."""
    rows = unparsed = 0
    insert = f"INSERT INTO {table.name} VALUES ({', '.join('?' for _ in table.columns)})"
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        expected = [column.header for column in table.columns]
        if header != expected:
            raise ValueError(f"{path.name}: header {header} does not match expected {expected}")
        batch: list[list[object]] = []
        for line in reader:
            if len(line) != len(table.columns):
                raise ValueError(f"{path.name}: row {rows + 2} has {len(line)} fields, expected {len(table.columns)}")
            values = []
            for cell, column in zip(line, table.columns, strict=True):
                value, ok = parse_cell(cell, column.kind)
                unparsed += not ok
                values.append(value)
            batch.append(values)
            rows += 1
            if len(batch) >= BATCH_ROWS:
                connection.executemany(insert, batch)
                batch.clear()
        connection.executemany(insert, batch)
    return rows, unparsed


def create_indexes(connection: sqlite3.Connection, table: Table) -> None:
    for column in table.indexes:
        connection.execute(f"CREATE INDEX ix_{table.name}_{column} ON {table.name}({column})")


def build(
    raw_dir: Path, db_path: Path, derive: bool = True, keep_geolocation: bool = False
) -> dict[str, tuple[int, int]]:
    """Build the database from the CSVs in raw_dir. Returns {table: (rows, unparsed cells)}.

    The raw geolocation table is profiled and then dropped unless keep_geolocation is set (decision D15).
    """
    missing = [table.file for table in TABLES if not (raw_dir / table.file).is_file()]
    if missing:
        raise FileNotFoundError(f"missing in {raw_dir}: {', '.join(missing)}. Download them from {DATASET_URL}")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = db_path.with_name(db_path.name + ".building")
    temporary.unlink(missing_ok=True)
    connection = sqlite3.connect(temporary)
    counts: dict[str, tuple[int, int]] = {}
    try:
        connection.execute(MANIFEST_SQL)
        loaded_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        for table in TABLES:
            path = raw_dir / table.file
            create_table(connection, table)
            counts[table.name] = load_table(connection, table, path)
            create_indexes(connection, table)
            connection.execute(
                "INSERT INTO load_manifest VALUES (?, ?, ?, ?, ?, ?)",
                (table.name, table.file, sha256_of(path), *counts[table.name], loaded_at),
            )
        if derive:
            from scripts.derive_real_data import derive_tables

            derive_tables(connection, keep_geolocation=keep_geolocation)
        connection.commit()
        connection.execute("VACUUM")
    except BaseException:
        connection.close()
        temporary.unlink(missing_ok=True)  # never leave a half-built database behind
        raise
    connection.close()
    os.replace(temporary, db_path)
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--raw", type=Path, default=DEFAULT_RAW, help="folder holding the 9 Olist CSV files")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="SQLite file to write (replaced if present)")
    parser.add_argument("--raw-only", action="store_true", help="skip the derived tables")
    parser.add_argument("--keep-geolocation", action="store_true", help="keep the 1M-row raw geolocation table")
    args = parser.parse_args(argv)
    started = time.perf_counter()
    try:
        counts = build(args.raw, args.db, derive=not args.raw_only, keep_geolocation=args.keep_geolocation)
    except (FileNotFoundError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    for name, (rows, unparsed) in counts.items():
        print(f"{name:22} {rows:>9,} rows  {unparsed} unparsed cells")
    size_mb = args.db.stat().st_size / 1e6
    print(f"wrote {args.db} ({size_mb:.1f} MB) in {time.perf_counter() - started:.1f} s")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    raise SystemExit(main())
