"""Governed metric layer for delivery operations. Each metric is defined here once, as a ratio of two sums.

Metrics read ``order_facts`` (one row per order). A seller question reads ``order_seller_facts`` instead (one row
per order and seller): an order with two sellers then counts for both (decision D14), and the result says so in
``grain_note``. Periods are purchase dates, because the delivery promise is set at purchase. Definitions and their
reasons are in docs/MIGRATION_PLAN.md section 2 and the glossary.
"""

from __future__ import annotations

import datetime
import sqlite3
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tools.dataset import SELLER_ID_PATTERN, State
from tools.db import fetch_with_timeout
from tools.errors import InvalidRequestError
from tools.evidence import evidence_id

MetricName = Literal[
    "late_delivery_rate",
    "on_time_rate",
    "avg_days_late",
    "avg_delivery_days",
    "avg_review_score",
    "low_review_rate",
    "cancellation_rate",
    "order_count",
    "delivered_orders",
    "gmv",
    "freight_share",
    "late_hand_over_rate",
]
GroupBy = Literal["customer_state", "seller", "seller_state", "month", "quarter", "lateness", "destination", "category"]
Unit = Literal["percent", "days", "score", "orders", "brl"]
Grain = Literal["order", "order_seller"]

FIRST_MONTH_OF_QUARTER = {1: 1, 2: 4, 3: 7, 4: 10}
DEFAULT_TOP_N = 30
MAX_TOP_N = 100
DELIVERED = "SUM(is_delivered)"
GRAIN_NOTES = {
    "order": "One row per order.",
    "order_seller": "One row per order and seller: an order with items from two sellers counts for both.",
}


@dataclass(frozen=True)
class MetricDefinition:
    numerator: str
    denominator: str | None
    unit: Unit
    scale: float = 1.0
    digits: int = 2
    needs_seller_grain: bool = False


METRICS: dict[str, MetricDefinition] = {
    "late_delivery_rate": MetricDefinition("SUM(is_late)", DELIVERED, "percent", 100.0),
    "on_time_rate": MetricDefinition("SUM(CASE WHEN is_late = 0 THEN 1 ELSE 0 END)", DELIVERED, "percent", 100.0),
    "avg_days_late": MetricDefinition(
        "SUM(CASE WHEN is_late = 1 THEN days_late END)", "SUM(CASE WHEN is_late = 1 THEN 1 ELSE 0 END)", "days"
    ),
    "avg_delivery_days": MetricDefinition("SUM(CASE WHEN is_delivered = 1 THEN delivery_days END)", DELIVERED, "days"),
    "avg_review_score": MetricDefinition("SUM(review_score)", "COUNT(review_score)", "score", digits=3),
    "low_review_rate": MetricDefinition(
        "SUM(CASE WHEN review_score <= 2 THEN 1 ELSE 0 END)", "COUNT(review_score)", "percent", 100.0
    ),
    "cancellation_rate": MetricDefinition("SUM(is_cancelled)", "COUNT(*)", "percent", 100.0),
    "order_count": MetricDefinition("COUNT(DISTINCT order_id)", None, "orders", digits=0),
    "delivered_orders": MetricDefinition(
        "COUNT(DISTINCT CASE WHEN is_delivered = 1 THEN order_id END)", None, "orders", digits=0
    ),
    "gmv": MetricDefinition("SUM(CASE WHEN is_delivered = 1 THEN items_price END)", None, "brl"),
    "freight_share": MetricDefinition(
        "SUM(CASE WHEN is_delivered = 1 THEN freight_value END)",
        "SUM(CASE WHEN is_delivered = 1 THEN items_price + freight_value END)",
        "percent",
        100.0,
    ),
    "late_hand_over_rate": MetricDefinition(
        "SUM(CASE WHEN is_delivered = 1 AND carrier_ts > shipping_limit_date THEN 1 ELSE 0 END)",
        DELIVERED,
        "percent",
        100.0,
        needs_seller_grain=True,
    ),
}
ADDITIVE_METRICS = frozenset({"order_count", "delivered_orders", "gmv"})
GROUP_EXPRESSIONS: dict[str, str] = {
    "customer_state": "customer_state",
    "seller": "seller_id",
    "seller_state": "seller_state",
    "month": "purchase_month",
    "quarter": "substr(purchase_date, 1, 4) || '-Q' || ((CAST(substr(purchase_date, 6, 2) AS INTEGER) + 2) / 3)",
    "destination": "destination",
    "category": "category",
    # Late against on-time orders, for questions such as "how do reviews differ when an order arrives late?"
    "lateness": "CASE WHEN is_late = 1 THEN 'late' WHEN is_late = 0 THEN 'on_time' ELSE 'not_delivered' END",
}
TIME_GROUPS = frozenset({"month", "quarter"})


def metric_expression(metric: str) -> str:
    """The SQL for one metric. A ratio with an empty denominator is NULL, never zero."""
    definition = METRICS[metric]
    if definition.denominator is None:
        return f"{definition.numerator} * 1.0"
    return f"{definition.scale} * {definition.numerator} / NULLIF({definition.denominator}, 0)"


class Period(BaseModel):
    """An inclusive range of purchase dates."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    start: datetime.date
    end: datetime.date

    @model_validator(mode="before")
    @classmethod
    def _from_text(cls, value: object) -> object:
        """Also accept "2018-01-01..2018-03-31", the form the agent's result summaries show the model."""
        if isinstance(value, str) and ".." in value:
            start, _, end = value.partition("..")
            return {"start": start.strip(), "end": end.strip()}
        return value

    @model_validator(mode="after")
    def _start_not_after_end(self) -> Period:
        if self.start > self.end:
            raise ValueError("period start must not be after its end")
        return self

    @classmethod
    def quarter(cls, year: int, quarter: int) -> Period:
        first_month = FIRST_MONTH_OF_QUARTER[quarter]
        start = datetime.date(year, first_month, 1)
        next_start = datetime.date(year + 1, 1, 1) if quarter == 4 else datetime.date(year, first_month + 3, 1)
        return cls(start=start, end=next_start - datetime.timedelta(days=1))


class MetricFilters(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    customer_state: State | None = None
    seller_id: str | None = Field(default=None, pattern=SELLER_ID_PATTERN)
    seller_state: State | None = None
    destination: str | None = Field(default=None, min_length=1, max_length=80)
    category: str | None = Field(default=None, min_length=1, max_length=80)


class MetricRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric: MetricName
    period: Period
    filters: MetricFilters = MetricFilters()
    group_by: GroupBy | None = None
    min_delivered: int = Field(default=0, ge=0, le=10_000, description="Leave out groups with fewer delivered orders.")
    top_n: int = Field(default=DEFAULT_TOP_N, ge=1, le=MAX_TOP_N)


class MetricRow(BaseModel):
    group: str
    value: float | None
    orders: int
    delivered: int


class MetricResult(BaseModel):
    evidence_id: str
    metric: MetricName
    unit: Unit
    period: Period
    filters: MetricFilters
    group_by: GroupBy | None
    grain: Grain
    grain_note: str
    value: float | None = Field(description="The metric over everything the filters select. None means no data.")
    orders: int
    delivered: int
    rows: list[MetricRow]
    rows_total: int = Field(description="Groups that passed min_delivered, before top_n was applied.")
    groups_below_minimum: int
    min_delivered: int
    no_data: bool
    sql: str
    params: list[str]


class ComparisonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric: MetricName
    period_a: Period
    period_b: Period
    filters: MetricFilters = MetricFilters()
    group_by: GroupBy | None = None
    min_delivered: int = Field(default=0, ge=0, le=10_000)
    top_n: int = Field(default=DEFAULT_TOP_N, ge=1, le=MAX_TOP_N)


class ComparisonRow(BaseModel):
    group: str
    value_a: float | None
    value_b: float | None
    change: float | None = Field(description="value_b - value_a, in the metric's unit (points for a percentage).")
    pct_change: float | None = Field(description="Relative change in percent of value_a.")
    delivered_a: int = 0
    delivered_b: int = 0


class ComparisonResult(BaseModel):
    evidence_id: str
    metric: MetricName
    unit: Unit
    change_unit: str
    period_a: Period
    period_b: Period
    filters: MetricFilters
    group_by: GroupBy | None
    grain: Grain
    grain_note: str
    total: ComparisonRow
    rows: list[ComparisonRow]
    rows_total: int
    no_data: bool
    sql: str
    params_a: list[str]
    params_b: list[str]


def grain_for(metric: str, filters: MetricFilters, group_by: str | None) -> Grain:
    if METRICS[metric].needs_seller_grain or group_by in ("seller", "seller_state"):
        return "order_seller"
    return "order_seller" if filters.seller_id or filters.seller_state else "order"


def source_table(grain: Grain) -> str:
    return "order_seller_facts" if grain == "order_seller" else "order_facts"


def where_clause(filters: MetricFilters) -> tuple[str, list[str]]:
    """Filter SQL after the period. Values are always bound as parameters, never joined into the text."""
    clauses = ["purchase_date BETWEEN ? AND ?"]
    params: list[str] = []
    for column in ("customer_state", "seller_id", "seller_state", "destination", "category"):
        value = getattr(filters, column)
        if value is not None:
            clauses.append(f"{column} = ?")
            params.append(value)
    return "WHERE " + " AND ".join(clauses), params


def build_select(columns: str, grain: Grain, filters: MetricFilters, grouped: bool) -> tuple[str, list[str]]:
    where, params = where_clause(filters)
    group_sql = " GROUP BY 1" if grouped else ""
    return f"SELECT {columns} FROM {source_table(grain)} {where}{group_sql}", params


def period_params(period: Period, params: list[str]) -> list[str]:
    return [period.start.isoformat(), period.end.isoformat(), *params]


def round_metric(metric: str, value: float | None) -> float | None:
    if value is None:
        return None
    digits = METRICS[metric].digits
    return round(value) if digits == 0 else round(value, digits + 2)


@dataclass
class Aggregate:
    value: float | None
    orders: int
    delivered: int
    rows: list[MetricRow]
    sql: str
    params: list[str]


def aggregate(
    connection: sqlite3.Connection,
    metric: str,
    period: Period,
    filters: MetricFilters,
    group_by: str | None,
    grain: Grain,
) -> Aggregate:
    """The ungrouped value with its order counts, and the grouped rows when asked for."""
    counts = "COUNT(DISTINCT order_id) AS orders, COUNT(DISTINCT CASE WHEN is_delivered = 1 THEN order_id END)"
    total_sql, filter_params = build_select(f"{metric_expression(metric)} AS value, {counts}", grain, filters, False)
    params = period_params(period, filter_params)
    _, total_rows = fetch_with_timeout(connection, total_sql, params)
    value, orders, delivered = total_rows[0] if total_rows else (None, 0, 0)
    rows: list[MetricRow] = []
    sql = total_sql
    if group_by is not None:
        columns = f"{GROUP_EXPRESSIONS[group_by]} AS grp, {metric_expression(metric)} AS value, {counts}"
        sql, _ = build_select(columns, grain, filters, True)
        _, grouped = fetch_with_timeout(connection, sql, params)
        rows = [
            MetricRow(group=str(row[0]), value=round_metric(metric, row[1]), orders=row[2], delivered=row[3])
            for row in grouped
            if row[0] is not None
        ]
    return Aggregate(round_metric(metric, value), orders or 0, delivered or 0, rows, sql, params)


def _rank(rows: list[MetricRow], group_by: str | None) -> list[MetricRow]:
    if group_by in TIME_GROUPS:
        return sorted(rows, key=lambda row: row.group)
    return sorted(rows, key=lambda row: (row.value is None, -(row.value or 0.0), row.group))


def compute_metric(connection: sqlite3.Connection, request: MetricRequest) -> MetricResult:
    """Compute one metric, optionally grouped. An empty result is reported as no data, never as zero."""
    grain = grain_for(request.metric, request.filters, request.group_by)
    result = aggregate(connection, request.metric, request.period, request.filters, request.group_by, grain)
    kept = [row for row in result.rows if row.delivered >= request.min_delivered]
    ranked = _rank(kept, request.group_by)
    return MetricResult(
        evidence_id=evidence_id("compute_metric", request.model_dump(mode="json")),
        metric=request.metric,
        unit=METRICS[request.metric].unit,
        period=request.period,
        filters=request.filters,
        group_by=request.group_by,
        grain=grain,
        grain_note=GRAIN_NOTES[grain],
        value=result.value,
        orders=result.orders,
        delivered=result.delivered,
        rows=ranked[: request.top_n],
        rows_total=len(kept),
        groups_below_minimum=len(result.rows) - len(kept),
        min_delivered=request.min_delivered,
        no_data=result.value is None,
        sql=result.sql,
        params=result.params,
    )


def comparison_row(
    metric: str, group: str, a: MetricRow | Aggregate | None, b: MetricRow | Aggregate | None
) -> ComparisonRow:
    value_a = a.value if a else (0.0 if metric in ADDITIVE_METRICS else None)
    value_b = b.value if b else (0.0 if metric in ADDITIVE_METRICS else None)
    change: float | None = None
    pct_change: float | None = None
    if value_a is not None and value_b is not None:
        change = round_metric(metric, value_b - value_a)
        if change is not None and value_a != 0:
            pct_change = round(change / abs(value_a) * 100, 4)
    return ComparisonRow(
        group=group,
        value_a=value_a,
        value_b=value_b,
        change=change,
        pct_change=pct_change,
        delivered_a=a.delivered if a else 0,
        delivered_b=b.delivered if b else 0,
    )


def compare_periods(connection: sqlite3.Connection, request: ComparisonRequest) -> ComparisonResult:
    """Compare a metric between two periods, overall and by group (change is period B minus period A)."""
    if request.period_a == request.period_b:
        raise InvalidRequestError("period_a and period_b are the same, so there is nothing to compare.")
    grain = grain_for(request.metric, request.filters, request.group_by)
    a = aggregate(connection, request.metric, request.period_a, request.filters, request.group_by, grain)
    b = aggregate(connection, request.metric, request.period_b, request.filters, request.group_by, grain)
    rows_a, rows_b = {row.group: row for row in a.rows}, {row.group: row for row in b.rows}
    rows = [
        comparison_row(request.metric, group, rows_a.get(group), rows_b.get(group))
        for group in sorted(rows_a.keys() | rows_b.keys())
    ]
    rows = [row for row in rows if min(row.delivered_a, row.delivered_b) >= request.min_delivered]
    if request.group_by not in TIME_GROUPS:
        rows.sort(key=lambda row: (row.change is None, -abs(row.change or 0.0), row.group))
    unit = METRICS[request.metric].unit
    return ComparisonResult(
        evidence_id=evidence_id("compare_periods", request.model_dump(mode="json")),
        metric=request.metric,
        unit=unit,
        change_unit="percentage points" if unit == "percent" else unit,
        period_a=request.period_a,
        period_b=request.period_b,
        filters=request.filters,
        group_by=request.group_by,
        grain=grain,
        grain_note=GRAIN_NOTES[grain],
        total=comparison_row(request.metric, "total", a, b),
        rows=rows[: request.top_n],
        rows_total=len(rows),
        no_data=a.value is None and b.value is None,
        sql=a.sql,
        params_a=a.params,
        params_b=b.params,
    )
