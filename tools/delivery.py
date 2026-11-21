"""``check_delivery_stage``: where late orders lose time, at the seller's hand-over or in transit.

Population: delivered orders with a single seller, because the carrier hand-over date is recorded per order and
cannot be split between two sellers. The seller hands over late when the carrier date is after the item's shipping
limit date. Timestamp problems (D5) are not removed; the result counts how many rows carry them.
"""

from __future__ import annotations

import sqlite3
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from tools.db import fetch_with_timeout
from tools.errors import InvalidRequestError
from tools.evidence import evidence_id
from tools.metrics import MetricFilters, Period, period_params, where_clause

StageGroup = Literal["customer_state", "seller", "seller_state"]
GROUP_COLUMNS = {"customer_state": "customer_state", "seller": "seller_id", "seller_state": "seller_state"}
POPULATION = "Delivered orders with a single seller (the hand-over date is per order)."
COLUMNS = """
    COUNT(*) AS delivered,
    SUM(is_late) AS late,
    100.0 * SUM(is_late) / COUNT(*) AS late_pct,
    100.0 * SUM(carrier_ts > shipping_limit_date) / COUNT(*) AS late_hand_over_pct,
    100.0 * SUM(CASE WHEN is_late = 1 AND carrier_ts > shipping_limit_date THEN 1 ELSE 0 END)
        / NULLIF(SUM(is_late), 0) AS late_orders_with_late_hand_over_pct,
    AVG(julianday(carrier_ts) - julianday(purchase_date)) AS avg_hand_over_days,
    AVG(julianday(delivered_ts) - julianday(carrier_ts)) AS avg_carrier_leg_days,
    AVG(julianday(estimated_date) - julianday(purchase_date)) AS avg_promised_days,
    AVG(distance_km) AS avg_distance_km,
    SUM(flag_timestamp_order) AS rows_with_timestamp_flags
"""
FIELDS = (
    "delivered",
    "late",
    "late_pct",
    "late_hand_over_pct",
    "late_orders_with_late_hand_over_pct",
    "avg_hand_over_days",
    "avg_carrier_leg_days",
    "avg_promised_days",
    "avg_distance_km",
    "rows_with_timestamp_flags",
)


class DeliveryStageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period: Period
    filters: MetricFilters = MetricFilters()
    group_by: StageGroup | None = None
    states: list[str] = Field(default_factory=list, max_length=10, description="Only these customer states.")
    min_delivered: int = Field(default=0, ge=0, le=10_000)
    top_n: int = Field(default=10, ge=1, le=30)


class StageRow(BaseModel):
    group: str
    delivered: int
    late: int
    late_pct: float | None
    late_hand_over_pct: float | None
    late_orders_with_late_hand_over_pct: float | None
    avg_hand_over_days: float | None
    avg_carrier_leg_days: float | None
    avg_promised_days: float | None
    avg_distance_km: float | None
    rows_with_timestamp_flags: int


class DeliveryStageResult(BaseModel):
    evidence_id: str
    period: Period
    filters: MetricFilters
    group_by: StageGroup | None
    states: list[str]
    population: str
    total: StageRow
    rows: list[StageRow]
    rows_total: int
    no_data: bool
    sql: str
    params: list[str]


def _row(group: str, values: tuple) -> StageRow:
    data = dict(zip(FIELDS, values))
    for key, value in data.items():
        if isinstance(value, float):
            data[key] = round(value, 4 if key.endswith("pct") else 2)
    data["late"] = data["late"] or 0
    data["rows_with_timestamp_flags"] = data["rows_with_timestamp_flags"] or 0
    return StageRow(group=group, **data)


def check_delivery_stage(connection: sqlite3.Connection, request: DeliveryStageRequest) -> DeliveryStageResult:
    states = [state.upper() for state in request.states]
    if any(len(state) != 2 or not state.isalpha() for state in states):
        raise InvalidRequestError("states must be two-letter state codes such as RJ.")
    where, filter_params = where_clause(request.filters)
    where += " AND is_delivered = 1 AND seller_count = 1"
    if states:
        where += f" AND customer_state IN ({', '.join('?' for _ in states)})"
        filter_params = [*filter_params, *states]
    params = period_params(request.period, filter_params)
    total_sql = f"SELECT {COLUMNS} FROM order_seller_facts {where}"
    _, total_rows = fetch_with_timeout(connection, total_sql, params)
    total = _row("total", tuple(total_rows[0]))
    rows: list[StageRow] = []
    sql = total_sql
    if request.group_by is not None:
        sql = f"SELECT {GROUP_COLUMNS[request.group_by]} AS grp, {COLUMNS} FROM order_seller_facts {where} GROUP BY 1"
        _, grouped = fetch_with_timeout(connection, sql, params)
        rows = [_row(str(row[0]), tuple(row[1:])) for row in grouped if row[0] is not None]
        rows = [row for row in rows if row.delivered >= request.min_delivered]
        rows.sort(key=lambda row: (-(row.late_pct or 0.0), row.group))
    return DeliveryStageResult(
        evidence_id=evidence_id("check_delivery_stage", request.model_dump(mode="json")),
        period=request.period,
        filters=request.filters,
        group_by=request.group_by,
        states=states,
        population=POPULATION,
        total=total,
        rows=rows[: request.top_n],
        rows_total=len(rows),
        no_data=total.delivered == 0,
        sql=sql,
        params=params,
    )
