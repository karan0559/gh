"""The ``check_evidence`` tool: the analysis playbook's four cause checks, as governed queries.

A breakdown shows where a change happened. These checks look for separate evidence of why. Each query is written
and tested once here, because free-form SQL from a model proved too coarse in real runs: summing stock over a
quarter hides zero-stock weeks, for example. Every value is bound as a parameter.
"""

from __future__ import annotations

import sqlite3
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tools.db import fetch_with_timeout
from tools.evidence import evidence_id
from tools.metrics import Period, RegionFilter

CheckName = Literal["stock", "returns", "last_orders", "campaigns"]
MAX_IDS = 20

_STOCK_SQL = """
SELECT i.product_id, r.region_name AS region, COUNT(*) AS zero_stock_weeks,
       MIN(i.week_start) AS first_week, MAX(i.week_start) AS last_week,
       SUM((SELECT COUNT(*) FROM order_items oi JOIN orders o ON o.order_id = oi.order_id
            WHERE oi.product_id = i.product_id AND o.region_id = i.region_id AND o.status = 'completed'
              AND o.order_date BETWEEN i.week_start AND date(i.week_start, '+6 days'))) AS lines_sold_in_zero_weeks
FROM inventory_weekly i JOIN regions r ON r.region_id = i.region_id
WHERE i.stock_on_hand = 0 AND i.week_start BETWEEN ? AND ? {products} {region}
GROUP BY i.product_id, r.region_name ORDER BY zero_stock_weeks DESC, i.product_id, r.region_name
"""
_RETURNS_SQL = """
SELECT x.product_id, COALESCE(r.region_name, 'unassigned') AS region, x.reason,
       SUM(CASE WHEN o.order_date BETWEEN ? AND ? THEN 1 ELSE 0 END) AS returns_a,
       SUM(CASE WHEN o.order_date BETWEEN ? AND ? THEN 1 ELSE 0 END) AS returns_b
FROM returns x JOIN orders o ON o.order_id = x.order_id LEFT JOIN regions r ON r.region_id = o.region_id
WHERE o.status = 'completed' AND o.order_date BETWEEN ? AND ? {products} {region}
GROUP BY x.product_id, r.region_name, x.reason
ORDER BY returns_b - returns_a DESC, x.product_id, region, x.reason
"""
_LAST_ORDERS_SQL = """
SELECT o.customer_id, MAX(o.order_date) AS last_order,
       SUM(CASE WHEN o.order_date BETWEEN ? AND ? THEN 1 ELSE 0 END) AS orders_a,
       SUM(CASE WHEN o.order_date BETWEEN ? AND ? THEN 1 ELSE 0 END) AS orders_b
FROM orders o WHERE o.status = 'completed' AND o.customer_id IN ({customers})
GROUP BY o.customer_id ORDER BY o.customer_id
"""
_CAMPAIGNS_SQL = """
SELECT c.campaign_id, c.campaign_name, COALESCE(r.region_name, 'all') AS region,
       COALESCE(c.category, 'all') AS category, c.discount_pct, c.start_date, c.end_date
FROM campaigns c LEFT JOIN regions r ON r.region_id = c.region_id
WHERE c.end_date >= ? AND c.end_date < ? {region}
ORDER BY c.end_date, c.campaign_id
"""


class CheckRequest(BaseModel):
    """period_a is the earlier period and period_b the later one, as in compare_periods."""

    model_config = ConfigDict(extra="forbid")

    check: CheckName
    period_a: Period
    period_b: Period
    region: RegionFilter | None = None
    product_ids: list[str] = Field(default_factory=list, max_length=MAX_IDS)
    customer_ids: list[str] = Field(default_factory=list, max_length=MAX_IDS)

    @model_validator(mode="after")
    def _valid(self) -> CheckRequest:
        if self.period_a.start >= self.period_b.start:
            raise ValueError("period_a must start before period_b")
        if self.check == "last_orders" and not self.customer_ids:
            raise ValueError("the last_orders check needs customer_ids")
        for value in self.product_ids:
            if not (len(value) == 4 and value.startswith("P-") and value[2:].isdigit()):
                raise ValueError(f"not a product ID: {value}")
        for value in self.customer_ids:
            if not (value.startswith("CU-") and value[3:4] in "RB" and value[4:].isdigit()):
                raise ValueError(f"not a customer ID: {value}")
        return self


class CheckResult(BaseModel):
    evidence_id: str
    check: CheckName
    meaning: str = Field(description="How to read the columns.")
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    no_data: bool


MEANINGS: dict[str, str] = {
    "stock": "Weeks in period_b with zero stock, by product and region. stockout is 1 only if nothing sold in "
    "those weeks, because stock records can read zero while sales continue.",
    "returns": "Returns by product, region and reason, for orders in each period. A reason that rises sharply in "
    "period_b is evidence; rows are sorted by the rise.",
    "last_orders": "Each customer's last completed order. stopped is 1 if they ordered in period_a but not in "
    "period_b.",
    "campaigns": "Campaigns that ended after period_a began and before period_b began. Region 'all' means every "
    "region.",
}


def _placeholders(values: list[str]) -> str:
    return ", ".join("?" for _ in values)


def _region_clause(region: str | None, params: list[Any], allow_all: bool = False) -> str:
    if region is None:
        return ""
    if region == "unassigned":
        return "AND r.region_name IS NULL"
    params.append(region)
    return "AND (r.region_name = ? OR c.region_id IS NULL)" if allow_all else "AND r.region_name = ?"


def _stock(request: CheckRequest) -> tuple[str, list[Any]]:
    params: list[Any] = [request.period_b.start.isoformat(), request.period_b.end.isoformat()]
    products = ""
    if request.product_ids:
        products = f"AND i.product_id IN ({_placeholders(request.product_ids)})"
        params += request.product_ids
    region = _region_clause(request.region, params)
    return _STOCK_SQL.format(products=products, region=region), params


def _returns(request: CheckRequest) -> tuple[str, list[Any]]:
    a, b = request.period_a, request.period_b
    params: list[Any] = [a.start.isoformat(), a.end.isoformat(), b.start.isoformat(), b.end.isoformat()]
    params += [a.start.isoformat(), b.end.isoformat()]
    products = ""
    if request.product_ids:
        products = f"AND x.product_id IN ({_placeholders(request.product_ids)})"
        params += request.product_ids
    region = _region_clause(request.region, params)
    return _RETURNS_SQL.format(products=products, region=region), params


def _last_orders(request: CheckRequest) -> tuple[str, list[Any]]:
    a, b = request.period_a, request.period_b
    params: list[Any] = [a.start.isoformat(), a.end.isoformat(), b.start.isoformat(), b.end.isoformat()]
    params += request.customer_ids
    return _LAST_ORDERS_SQL.format(customers=_placeholders(request.customer_ids)), params


def _campaigns(request: CheckRequest) -> tuple[str, list[Any]]:
    params: list[Any] = [request.period_a.start.isoformat(), request.period_b.start.isoformat()]
    region = _region_clause(request.region, params, allow_all=True)
    return _CAMPAIGNS_SQL.format(region=region), params


_BUILDERS = {"stock": _stock, "returns": _returns, "last_orders": _last_orders, "campaigns": _campaigns}


def _add_flags(check: str, columns: list[str], rows: list[list[Any]]) -> tuple[list[str], list[list[Any]]]:
    """Derived flags, so the reading rule is applied in code rather than left to the model."""
    if check == "stock":
        sold = columns.index("lines_sold_in_zero_weeks")
        return [*columns, "stockout"], [[*row, int(row[sold] == 0)] for row in rows]
    if check == "last_orders":
        before, after = columns.index("orders_a"), columns.index("orders_b")
        return [*columns, "stopped"], [[*row, int(row[before] > 0 and row[after] == 0)] for row in rows]
    return columns, rows


def check_evidence(connection: sqlite3.Connection, request: CheckRequest) -> CheckResult:
    sql, params = _BUILDERS[request.check](request)
    columns, rows = fetch_with_timeout(connection, sql, params)
    columns, flagged = _add_flags(request.check, list(columns), [list(row) for row in rows])
    return CheckResult(
        evidence_id=evidence_id("check_evidence", request.model_dump(mode="json")),
        check=request.check,
        meaning=MEANINGS[request.check],
        columns=columns,
        rows=flagged,
        row_count=len(flagged),
        no_data=not flagged,
    )
