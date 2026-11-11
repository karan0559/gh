"""Governed metric layer. The official net-revenue definition lives here and nowhere else.

Every metric reads from ``NET_LINES_CTE``, one row per product per clean order, so gross, discount
and refund figures reconcile at any grouping.
"""

from __future__ import annotations

import datetime
import sqlite3
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tools.db import fetch_with_timeout
from tools.errors import InvalidRequestError
from tools.evidence import evidence_id

MetricName = Literal["gross_revenue", "net_revenue", "order_count", "aov", "return_rate"]
GroupBy = Literal["region", "category", "product", "channel", "segment", "customer"]
RegionFilter = Literal["North", "South", "East", "West", "unassigned"]
ChannelFilter = Literal["online", "store", "marketplace", "direct"]
SegmentFilter = Literal["retail", "b2b"]

UNASSIGNED = "unassigned"
ADDITIVE_METRICS = {"gross_revenue", "net_revenue", "order_count"}
FIRST_MONTH_OF_QUARTER = {1: 1, 2: 4, 3: 7, 4: 10}

# Completed orders only, keeping the lowest order_id per order_ref. De-duplication runs before any
# region or date filter, and uses IN because joining the MIN subquery was over 100 times slower.
# Refunds are attributed to the original order's date, not the return date.
NET_LINES_CTE = """
WITH clean_orders AS MATERIALIZED (
    SELECT order_id, order_date, region_id, channel_id, customer_id
    FROM orders
    WHERE order_id IN (SELECT MIN(order_id) FROM orders WHERE status = 'completed' GROUP BY order_ref)
      AND order_date BETWEEN ? AND ?
),
lines AS (
    SELECT i.order_id, i.product_id, SUM(i.line_gross) AS gross, SUM(i.line_discount) AS discount,
           COUNT(*) AS line_count
    FROM order_items i
    JOIN clean_orders c ON c.order_id = i.order_id
    GROUP BY i.order_id, i.product_id
),
refunds AS (
    SELECT r.order_id, r.product_id, SUM(r.refund_amount) AS refund, COUNT(*) AS return_count
    FROM returns r
    JOIN clean_orders c ON c.order_id = r.order_id
    GROUP BY r.order_id, r.product_id
),
net_lines AS (
    SELECT c.order_id, c.region_id, c.channel_id, c.customer_id, l.product_id, l.gross, l.discount, l.line_count,
           COALESCE(x.refund, 0) AS refund, COALESCE(x.return_count, 0) AS return_count
    FROM lines l
    JOIN clean_orders c ON c.order_id = l.order_id
    LEFT JOIN refunds x ON x.order_id = l.order_id AND x.product_id = l.product_id
)
"""
DIMENSION_JOINS = """
FROM net_lines n
LEFT JOIN regions r ON r.region_id = n.region_id
JOIN channels ch ON ch.channel_id = n.channel_id
JOIN products p ON p.product_id = n.product_id
JOIN customers cu ON cu.customer_id = n.customer_id
"""
NET_EXPRESSION = "SUM(n.gross - n.discount - n.refund)"
METRIC_EXPRESSIONS: dict[str, str] = {
    "gross_revenue": "SUM(n.gross)",
    "net_revenue": NET_EXPRESSION,
    "order_count": "COUNT(DISTINCT n.order_id)",
    "aov": f"{NET_EXPRESSION} * 1.0 / NULLIF(COUNT(DISTINCT n.order_id), 0)",
    "return_rate": "SUM(n.return_count) * 1.0 / NULLIF(SUM(n.line_count), 0)",
}
GROUP_EXPRESSIONS: dict[str, str] = {
    "region": f"COALESCE(r.region_name, '{UNASSIGNED}')",
    "category": "p.category",
    "product": "n.product_id",
    "channel": "ch.channel_name",
    "segment": "cu.segment",
    "customer": "n.customer_id",
}


class Period(BaseModel):
    """An inclusive date range."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    start: datetime.date
    end: datetime.date

    @model_validator(mode="before")
    @classmethod
    def _from_text(cls, value: object) -> object:
        """Also accept "2026-07-01..2026-09-30", the form the agent's result summaries show the model."""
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
        """Return a calendar quarter. NovaRetail's fiscal year equals the calendar year."""
        first_month = FIRST_MONTH_OF_QUARTER[quarter]
        start = datetime.date(year, first_month, 1)
        next_start = datetime.date(year + 1, 1, 1) if quarter == 4 else datetime.date(year, first_month + 3, 1)
        return cls(start=start, end=next_start - datetime.timedelta(days=1))


class MetricFilters(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    region: RegionFilter | None = None
    category: str | None = None
    product_id: str | None = Field(default=None, pattern=r"^P-\d{2}$")
    channel: ChannelFilter | None = None
    segment: SegmentFilter | None = None
    customer_id: str | None = Field(default=None, pattern=r"^CU-[RB]\d{3,4}$")


class MetricRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric: MetricName
    period: Period
    filters: MetricFilters = MetricFilters()
    group_by: GroupBy | None = None


class MetricRow(BaseModel):
    group: str
    value: float | None


class MetricResult(BaseModel):
    evidence_id: str
    metric: MetricName
    period: Period
    filters: MetricFilters
    group_by: GroupBy | None
    value: float | None = Field(description="The metric over everything the filters select. None means no data.")
    rows: list[MetricRow]
    unassigned_value: float | None = Field(
        description="The metric for orders with no region. These cannot be attributed to any region."
    )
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


class ComparisonRow(BaseModel):
    group: str
    value_a: float | None
    value_b: float | None
    change: float | None
    pct_change: float | None


class ComparisonResult(BaseModel):
    evidence_id: str
    metric: MetricName
    period_a: Period
    period_b: Period
    filters: MetricFilters
    group_by: GroupBy | None
    total: ComparisonRow
    rows: list[ComparisonRow]
    no_data: bool
    sql: str
    params_a: list[str]
    params_b: list[str]


def where_clause(filters: MetricFilters) -> tuple[str, list[str]]:
    """Build the filter SQL. Values are always bound as parameters, never joined into the text."""
    clauses: list[str] = []
    params: list[str] = []
    if filters.region == UNASSIGNED:
        clauses.append("n.region_id IS NULL")
    elif filters.region is not None:
        clauses.append("r.region_name = ?")
        params.append(filters.region)
    for value, column in (
        (filters.category, "p.category"),
        (filters.product_id, "n.product_id"),
        (filters.channel, "ch.channel_name"),
        (filters.segment, "cu.segment"),
        (filters.customer_id, "n.customer_id"),
    ):
        if value is not None:
            clauses.append(f"{column} = ?")
            params.append(value)
    return (f"WHERE {' AND '.join(clauses)}" if clauses else ""), params


def build_select(columns: str, filters: MetricFilters, group_by: GroupBy | None) -> tuple[str, list[str]]:
    """Build a query over the clean lines, returning SQL and the parameters that follow the two period dates."""
    where, params = where_clause(filters)
    group_sql = "GROUP BY 1 ORDER BY 1" if group_by else ""
    return f"{NET_LINES_CTE} SELECT {columns} {DIMENSION_JOINS} {where} {group_sql}", params


def period_params(period: Period, params: list[str]) -> list[str]:
    return [period.start.isoformat(), period.end.isoformat(), *params]


def _round_metric(metric: str, value: float | None) -> float | None:
    if value is None:
        return None
    return round(value, 6 if metric == "return_rate" else 2)


def _aggregate(
    connection: sqlite3.Connection,
    metric: MetricName,
    period: Period,
    filters: MetricFilters,
    group_by: GroupBy | None,
) -> tuple[list[MetricRow], float | None, str, list[str]]:
    """Return the grouped rows, the ungrouped value, and the SQL and parameters of the main query."""
    expression = METRIC_EXPRESSIONS[metric]
    total_sql, total_params = build_select(f"{expression} AS value", filters, None)
    params = period_params(period, total_params)
    _, total_rows = fetch_with_timeout(connection, total_sql, params)
    value = _round_metric(metric, total_rows[0][0]) if total_rows else None
    if group_by is None:
        return [], value, total_sql, params
    group_sql, group_params = build_select(
        f"{GROUP_EXPRESSIONS[group_by]} AS grp, {expression} AS value", filters, group_by
    )
    grouped_params = period_params(period, group_params)
    _, rows = fetch_with_timeout(connection, group_sql, grouped_params)
    return (
        [MetricRow(group=row[0], value=_round_metric(metric, row[1])) for row in rows],
        value,
        group_sql,
        grouped_params,
    )


def _unassigned_value(
    connection: sqlite3.Connection, metric: MetricName, period: Period, filters: MetricFilters
) -> float | None:
    if filters.region is not None:
        return None
    unassigned_filters = filters.model_copy(update={"region": UNASSIGNED})
    _, value, _, _ = _aggregate(connection, metric, period, unassigned_filters, None)
    return value


def compute_metric(connection: sqlite3.Connection, request: MetricRequest) -> MetricResult:
    """Compute one metric, optionally grouped. An empty result is reported as no data, never as zero."""
    rows, value, sql, params = _aggregate(connection, request.metric, request.period, request.filters, request.group_by)
    return MetricResult(
        evidence_id=evidence_id("compute_metric", request.model_dump(mode="json")),
        metric=request.metric,
        period=request.period,
        filters=request.filters,
        group_by=request.group_by,
        value=value,
        rows=rows,
        unassigned_value=_unassigned_value(connection, request.metric, request.period, request.filters),
        no_data=value is None,
        sql=sql,
        params=params,
    )


def _comparison_row(metric: str, group: str, value_a: float | None, value_b: float | None) -> ComparisonRow:
    change: float | None = None
    pct_change: float | None = None
    if value_a is not None and value_b is not None:
        change = _round_metric(metric, value_b - value_a)
        if change is not None and value_a != 0:
            pct_change = round(change / abs(value_a) * 100, 4)
    return ComparisonRow(group=group, value_a=value_a, value_b=value_b, change=change, pct_change=pct_change)


def compare_periods(connection: sqlite3.Connection, request: ComparisonRequest) -> ComparisonResult:
    """Compare a metric between two periods, overall and by group (change is period B minus period A)."""
    if request.period_a == request.period_b:
        raise InvalidRequestError("period_a and period_b are the same, so there is nothing to compare.")
    rows_a, value_a, sql, params_a = _aggregate(
        connection, request.metric, request.period_a, request.filters, request.group_by
    )
    rows_b, value_b, _, params_b = _aggregate(
        connection, request.metric, request.period_b, request.filters, request.group_by
    )
    by_group_a = {row.group: row.value for row in rows_a}
    by_group_b = {row.group: row.value for row in rows_b}
    missing = 0.0 if request.metric in ADDITIVE_METRICS else None
    rows = [
        _comparison_row(request.metric, group, by_group_a.get(group, missing), by_group_b.get(group, missing))
        for group in sorted(by_group_a.keys() | by_group_b.keys())
    ]
    return ComparisonResult(
        evidence_id=evidence_id("compare_periods", request.model_dump(mode="json")),
        metric=request.metric,
        period_a=request.period_a,
        period_b=request.period_b,
        filters=request.filters,
        group_by=request.group_by,
        total=_comparison_row(request.metric, "total", value_a, value_b),
        rows=rows,
        no_data=value_a is None and value_b is None,
        sql=sql,
        params_a=params_a,
        params_b=params_b,
    )
