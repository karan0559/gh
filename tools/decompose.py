"""The ``decompose_change`` tool: split a net-revenue change into a bridge and contributions by dimension.

A contribution shows where a change happened. It does not prove why: a large fall can be seasonality
or noise, so the agent must check causes against other evidence.
"""

from __future__ import annotations

import sqlite3
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from tools.db import fetch_with_timeout
from tools.errors import InvalidRequestError, ReconciliationError
from tools.evidence import evidence_id
from tools.metrics import GROUP_EXPRESSIONS, GroupBy, MetricFilters, Period, build_select, period_params

RECONCILIATION_TOLERANCE_INR = 0.01
OTHER_GROUP = "all_other"
COMPONENTS = "SUM(n.gross) AS gross, SUM(n.discount) AS discount, SUM(n.refund) AS refund"


class DecomposeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric: Literal["net_revenue"] = "net_revenue"
    period_a: Period
    period_b: Period
    filters: MetricFilters = MetricFilters()
    dimensions: list[GroupBy] = Field(default=["product", "channel", "customer"], min_length=1)
    top_n: int = Field(default=10, ge=1, le=50)


class Bridge(BaseModel):
    """Effects on net revenue. A rise in discounts or refunds shows as a negative effect."""

    value_a: float
    value_b: float
    change: float
    gross_effect: float
    discount_effect: float
    refund_effect: float


class Contribution(Bridge):
    group: str
    share_of_change: float | None


class DimensionDecomposition(BaseModel):
    dimension: GroupBy
    contributions: list[Contribution] = Field(description="Largest changes first, then an all_other row if needed.")
    other_group_count: int
    residual: float = Field(description="Total change minus the sum of the rounded contributions.")


class DecomposeResult(BaseModel):
    evidence_id: str
    period_a: Period
    period_b: Period
    filters: MetricFilters
    total: Bridge
    decompositions: list[DimensionDecomposition]
    no_data: bool
    sql: str
    params_a: list[str]
    params_b: list[str]


Components = tuple[float, float, float]
ZERO_COMPONENTS: Components = (0.0, 0.0, 0.0)


def _fetch_components(
    connection: sqlite3.Connection, period: Period, filters: MetricFilters, group_by: GroupBy | None
) -> dict[str, Components]:
    columns = f"{GROUP_EXPRESSIONS[group_by]} AS grp, {COMPONENTS}" if group_by else f"'total' AS grp, {COMPONENTS}"
    sql, params = build_select(columns, filters, group_by)
    _, rows = fetch_with_timeout(connection, sql, period_params(period, params))
    return {row[0]: (row[1], row[2], row[3]) for row in rows if row[1] is not None}


def _net(components: Components) -> float:
    gross, discount, refund = components
    return gross - discount - refund


def _bridge_values(a: Components, b: Components) -> dict[str, float]:
    return {
        "value_a": round(_net(a), 2),
        "value_b": round(_net(b), 2),
        "change": round(_net(b) - _net(a), 2),
        "gross_effect": round(b[0] - a[0], 2),
        "discount_effect": round(a[1] - b[1], 2),
        "refund_effect": round(a[2] - b[2], 2),
    }


def _contribution(group: str, a: Components, b: Components, total_change: float) -> Contribution:
    change = _net(b) - _net(a)
    share = round(change / total_change * 100, 2) if total_change else None
    return Contribution(group=group, share_of_change=share, **_bridge_values(a, b))


def _sum_components(rows: list[Components]) -> Components:
    return (sum(row[0] for row in rows), sum(row[1] for row in rows), sum(row[2] for row in rows))


def _decompose_dimension(
    dimension: GroupBy, groups_a: dict[str, Components], groups_b: dict[str, Components], total: Bridge, top_n: int
) -> DimensionDecomposition:
    names = groups_a.keys() | groups_b.keys()
    pairs = {name: (groups_a.get(name, ZERO_COMPONENTS), groups_b.get(name, ZERO_COMPONENTS)) for name in names}
    # Compare unrounded sums with the separately queried total, so this is a real check.
    unrounded_sum = sum(_net(b) - _net(a) for a, b in pairs.values())
    if abs(unrounded_sum - total.change) > RECONCILIATION_TOLERANCE_INR:
        raise ReconciliationError(f"{dimension} contributions sum to {unrounded_sum:.2f}, not {total.change:.2f}.")
    ranked = sorted(pairs, key=lambda name: (-abs(_net(pairs[name][1]) - _net(pairs[name][0])), name))
    top, rest = ranked[:top_n], ranked[top_n:]
    contributions = [_contribution(name, *pairs[name], total.change) for name in top]
    if rest:
        rest_a = _sum_components([pairs[name][0] for name in rest])
        rest_b = _sum_components([pairs[name][1] for name in rest])
        contributions.append(_contribution(OTHER_GROUP, rest_a, rest_b, total.change))
    residual = round(total.change - sum(row.change for row in contributions), 2)
    return DimensionDecomposition(
        dimension=dimension, contributions=contributions, other_group_count=len(rest), residual=residual
    )


def decompose_change(connection: sqlite3.Connection, request: DecomposeRequest) -> DecomposeResult:
    """Explain a change as period B minus period A. Raises if any dimension fails to reconcile."""
    if request.period_a == request.period_b:
        raise InvalidRequestError("period_a and period_b are the same, so there is nothing to compare.")
    totals_a = _fetch_components(connection, request.period_a, request.filters, None)
    totals_b = _fetch_components(connection, request.period_b, request.filters, None)
    a, b = totals_a.get("total", ZERO_COMPONENTS), totals_b.get("total", ZERO_COMPONENTS)
    total = Bridge(**_bridge_values(a, b))
    decompositions = [
        _decompose_dimension(
            dimension,
            _fetch_components(connection, request.period_a, request.filters, dimension),
            _fetch_components(connection, request.period_b, request.filters, dimension),
            total,
            request.top_n,
        )
        for dimension in request.dimensions
    ]
    sql, params = build_select(f"'total' AS grp, {COMPONENTS}", request.filters, None)
    return DecomposeResult(
        evidence_id=evidence_id("decompose_change", request.model_dump(mode="json")),
        period_a=request.period_a,
        period_b=request.period_b,
        filters=request.filters,
        total=total,
        decompositions=decompositions,
        no_data=not totals_a and not totals_b,
        sql=sql,
        params_a=period_params(request.period_a, params),
        params_b=period_params(request.period_b, params),
    )
