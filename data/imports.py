"""Normalize delivery CSVs and materialize a scoped, read-only analytical table."""

from __future__ import annotations

import calendar
import csv
import io
import re
import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from typing import Literal, cast

from pydantic import BaseModel, ConfigDict, Field

from tools.dataset import DataWindow
from tools.metrics import MetricName

MAX_CSV_BYTES = 1_000_000
MAX_UPLOAD_BODY = 2_000_000
MAX_ROWS = 10_000
MAX_COLUMNS = 40
UploadField = Literal["order_id", "promised_date", "delivered_date", "order_date", "destination", "category", "status"]
DateOrder = Literal["auto", "day_first", "month_first"]
Dimension = Literal["destination", "category"]
REQUIRED = ("order_id", "promised_date", "delivered_date")
ALIASES: dict[UploadField, tuple[str, ...]] = {
    "order_id": ("order id", "order number", "shipment id", "tracking number", "order reference"),
    "promised_date": ("promised date", "promised delivery date", "estimated delivery date", "delivery due", "eta"),
    "delivered_date": ("delivered date", "delivered at", "actual delivery date", "delivery date", "received date"),
    "order_date": ("order date", "purchase date", "created at", "order created", "purchase timestamp"),
    "destination": ("destination", "destination city", "destination region", "region", "city", "state", "market"),
    "category": ("category", "product category", "product group", "segment", "service level"),
    "status": ("status", "order status", "shipment status", "delivery status"),
}
DATE_PREFIX = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:[ T].+)?$")
NUMERIC_DATE = re.compile(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{4})$")
BASE_METRICS: tuple[MetricName, ...] = (
    "late_delivery_rate",
    "on_time_rate",
    "avg_days_late",
    "order_count",
    "delivered_orders",
)


class ImportErrorDetail(ValueError):
    """A user-correctable validation error with no source record values."""


class ImportInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    csv_text: str = Field(min_length=1, max_length=MAX_CSV_BYTES, repr=False)
    mapping: dict[UploadField, str | None] | None = None
    date_order: DateOrder = "auto"
    name: str = Field(default="Delivery import", min_length=1, max_length=80)


class ImportedOrder(BaseModel):
    cohort: date
    promised: date
    delivered: date | None
    destination: str | None = None
    category: str | None = None
    cancelled: bool = False


class ImportMonth(BaseModel):
    month: str
    delivered: int = 0
    late: int = 0


class ImportProfile(BaseModel):
    first: date
    last: date
    cohort: Literal["order_date", "promised_date"]
    metrics: tuple[MetricName, ...]
    dimensions: tuple[Dimension, ...]
    orders: int
    delivered: int
    late: int
    monthly: list[ImportMonth] = Field(default_factory=list)

    @property
    def window(self) -> DataWindow:
        # A month can be requested even if the file only covers part of it. Actual coverage remains visible.
        return self.first.replace(day=1), self.last.replace(day=calendar.monthrange(self.last.year, self.last.month)[1])


class ImportPreview(BaseModel):
    columns: list[str]
    mapping: dict[UploadField, str | None]
    column_quality: dict[str, dict[str, int | str]]
    issues: list[str]
    invalid_rows: int
    duplicate_orders: int
    profile: ImportProfile | None
    preview: list[ImportedOrder]


def _rows(text: str) -> tuple[list[str], list[tuple[int, list[str]]]]:
    try:
        size = len(text.encode("utf-8"))
    except UnicodeError as error:
        raise ImportErrorDetail("Save the spreadsheet as a UTF-8 CSV and try again.") from error
    if size > MAX_CSV_BYTES:
        raise ImportErrorDetail("Use a UTF-8 CSV no larger than 1 MB for agent imports.")
    try:
        reader = csv.reader(io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
        columns = [cell.strip() for cell in next(reader, [])]
        if not columns or len(columns) > MAX_COLUMNS or any(not column or len(column) > 100 for column in columns):
            raise ImportErrorDetail("Use a header row with up to 40 nonempty column names of at most 100 characters.")
        if len({column.casefold() for column in columns}) != len(columns):
            raise ImportErrorDetail("Use a different name for each header column.")
        rows = []
        for raw in reader:
            if not any(cell.strip() for cell in raw):
                continue
            rows.append((reader.line_num, [cell.strip() for cell in raw]))
            if len(rows) > MAX_ROWS:
                raise ImportErrorDetail("Split this file into imports of up to 10,000 orders.")
    except csv.Error as error:
        raise ImportErrorDetail("Check the CSV delimiters and quotation marks.") from error
    if not rows:
        raise ImportErrorDetail("Add at least one order below the CSV header.")
    return columns, rows


def _match_headers(columns: list[str], explicit: dict[UploadField, str | None] | None) -> dict[UploadField, str | None]:
    canonical = {column: re.sub(r"[^a-z0-9]+", " ", column.lower()).strip() for column in columns}
    mapping: dict[UploadField, str | None] = {}
    for field, synonyms in ALIASES.items():
        matches = [name for name, key in canonical.items() if key in synonyms]
        mapping[field] = matches[0] if len(matches) == 1 else None
    if explicit:
        mapping.update(explicit)
    selected = [value for value in mapping.values() if value is not None]
    if any(value not in columns for value in selected) or len(set(selected)) != len(selected):
        raise ImportErrorDetail("Map each role to a distinct column from this file.")
    return mapping


def normalize_date(value: str, order: DateOrder) -> date:
    if match := DATE_PREFIX.fullmatch(value):
        if match[1] != value:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        return date.fromisoformat(match[1])
    match = NUMERIC_DATE.fullmatch(value)
    if not match:
        raise ValueError("Enter a valid date.")
    first, second, year = map(int, match.groups())
    if order == "auto" and first <= 12 and second <= 12 and first != second:
        raise ValueError("Choose day-first or month-first for ambiguous dates.")
    day_first = order == "day_first" or (order == "auto" and first > 12)
    return date(year, second, first) if day_first else date(year, first, second)


def _infer_date_order(rows: list[tuple[int, list[str]]], positions: dict[UploadField, int]) -> DateOrder | None:
    date_positions = [index for field, index in positions.items() if field.endswith("_date")]
    conventions: set[DateOrder] = set()
    for _, row in rows:
        for index in date_positions:
            if index < len(row) and (match := NUMERIC_DATE.fullmatch(row[index])):
                first, second = int(match[1]), int(match[2])
                if first > 12 >= second:
                    conventions.add("day_first")
                if second > 12 >= first:
                    conventions.add("month_first")
    if len(conventions) > 1:
        return None
    return next(iter(conventions), "auto")


def _column_quality(columns: list[str], rows: list[tuple[int, list[str]]]) -> dict[str, dict[str, int | str]]:
    result: dict[str, dict[str, int | str]] = {}
    for position, column in enumerate(columns):
        filled = [row[position] for _, row in rows if len(row) > position and row[position]]
        sample = filled[:100]
        kind = "empty" if not sample else "text"
        if sample and all(DATE_PREFIX.fullmatch(value) or NUMERIC_DATE.fullmatch(value) for value in sample):
            kind = "date"
        elif sample and all(re.fullmatch(r"[+-]?\d+(?:\.\d+)?", value) for value in sample):
            kind = "number"
        result[column] = {"type": kind, "missing": len(rows) - len(filled)}
    return result


def _normal_row(values: dict[UploadField, str], order: DateOrder) -> ImportedOrder:
    dates: dict[str, date | None] = {}
    for key in ("order_date", "promised_date", "delivered_date"):
        if key not in values:
            continue
        value = values[cast(UploadField, key)]
        try:
            dates[key] = normalize_date(value, order) if value or key != "delivered_date" else None
        except ValueError as error:
            raise ValueError(f"{key} needs a valid date. Use YYYY-MM-DD or select a date order.") from error
    promised, delivered = dates["promised_date"], dates.get("delivered_date")
    assert promised is not None
    cohort = dates.get("order_date") or promised
    if dates.get("order_date") and (promised < cohort or (delivered and delivered < cohort)):
        raise ValueError("Promised and delivered dates must be on or after the order date.")
    status = values.get("status", "").casefold()
    cancelled = status in {"cancelled", "canceled", "unavailable"}
    if cancelled and delivered:
        raise ValueError("A cancelled order cannot have a delivery date.")
    if status == "delivered" and not delivered:
        raise ValueError("An order marked delivered needs an actual delivery date.")
    for dimension in ("destination", "category"):
        value = values.get(cast(UploadField, dimension), "")
        if len(value) > 80 or "@" in value or any(ord(character) < 32 for character in value):
            raise ValueError(f"Use short, non-personal group labels for {dimension}.")
    return ImportedOrder(
        cohort=cohort,
        promised=promised,
        delivered=delivered,
        destination=values.get("destination") or None,
        category=values.get("category") or None,
        cancelled=cancelled,
    )


def inspect_import(source: ImportInput) -> tuple[ImportPreview, list[ImportedOrder]]:
    columns, rows = _rows(source.csv_text)
    mapping = _match_headers(columns, source.mapping)
    missing = [field for field in REQUIRED if not mapping[cast(UploadField, field)]]
    issues = [f"Map required columns: {', '.join(missing)}."] if missing else []
    normalized: list[ImportedOrder] = []
    invalid = duplicates = 0
    seen: set[str] = set()
    positions = {field: columns.index(column) for field, column in mapping.items() if column is not None}
    if not missing:
        order = _infer_date_order(rows, positions) if source.date_order == "auto" else source.date_order
        if order is None:
            issues.append(
                "The file mixes day-first and month-first dates. Convert them to YYYY-MM-DD and upload again."
            )
        for line, row in rows:
            try:
                if len(row) != len(columns):
                    raise ValueError("The row has a different number of columns than the header.")
                values = {field: row[index] for field, index in positions.items()}
                order_id = values["order_id"]
                if not order_id:
                    raise ValueError("An order ID is required.")
                if order_id in seen:
                    duplicates += 1
                    raise ValueError("Duplicate order ID. Keep one row per order.")
                seen.add(order_id)
                normalized.append(_normal_row(values, order or "auto"))
            except ValueError as error:
                invalid += 1
                if len(issues) < 8:
                    issues.append(f"Line {line}: {error}")
    profile = None
    if normalized:
        months: dict[str, ImportMonth] = {}
        for order_row in normalized:
            month = order_row.cohort.isoformat()[:7]
            if month not in months:
                months[month] = ImportMonth(month=month)
            counts = months[month]
            if order_row.delivered is not None:
                counts.delivered += 1
                counts.late += int(order_row.delivered > order_row.promised)
        dimensions = tuple(
            cast(Dimension, dim) for dim in ("destination", "category") if any(getattr(row, dim) for row in normalized)
        )
        metrics = list(BASE_METRICS)
        if mapping["order_date"]:
            metrics.append("avg_delivery_days")
        if mapping["status"]:
            metrics.append("cancellation_rate")
        profile = ImportProfile(
            first=min(row.cohort for row in normalized),
            last=max(row.cohort for row in normalized),
            cohort="order_date" if mapping["order_date"] else "promised_date",
            metrics=tuple(metrics),
            dimensions=dimensions,
            orders=len(normalized),
            delivered=sum(counts.delivered for counts in months.values()),
            late=sum(counts.late for counts in months.values()),
            monthly=[months[month] for month in sorted(months)[-24:]],
        )
    return ImportPreview(
        columns=columns,
        mapping=mapping,
        column_quality=_column_quality(columns, rows),
        issues=issues,
        invalid_rows=invalid,
        duplicate_orders=duplicates,
        profile=profile,
        preview=normalized[:5],
    ), normalized


def materialize(database: Path, rows_json: str) -> None:
    """Write only normalized values into the temporary analytical table. The tool connections are read-only."""
    import json

    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("""
            CREATE TABLE order_facts (
                order_id INTEGER PRIMARY KEY, purchase_date TEXT NOT NULL, purchase_month TEXT NOT NULL,
                destination TEXT, category TEXT, is_delivered INTEGER NOT NULL, is_late INTEGER,
                days_late INTEGER, delivery_days INTEGER, is_cancelled INTEGER NOT NULL
            )
        """)
        for index, raw in enumerate(json.loads(rows_json), 1):
            row = ImportedOrder.model_validate(raw)
            days_late = (row.delivered - row.promised).days if row.delivered else None
            connection.execute(
                "INSERT INTO order_facts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    index,
                    row.cohort.isoformat(),
                    row.cohort.strftime("%Y-%m"),
                    row.destination or "Unspecified",
                    row.category or "Unspecified",
                    row.delivered is not None,
                    int(days_late > 0) if days_late is not None else None,
                    days_late,
                    (row.delivered - row.cohort).days if row.delivered else None,
                    row.cancelled,
                ),
            )
        connection.execute("CREATE INDEX orders_by_period ON order_facts(purchase_date)")
