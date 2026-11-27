"""``explain_rate_change``: split the change in a rate between two periods into mix and rate effects, by one dimension.

A rate R is the weighted average of each group's rate: R = sum of w_g * r_g, where w_g is the group's share of the
denominator (for example of delivered orders). With averages over the two periods marked by a bar:

    mix effect of g  = (w_b - w_a) * mean(r_a, r_b)      the group's share of orders moved
    rate effect of g = mean(w_a, w_b) * (r_b - r_a)      the rate moved within the group

Per group the two sum exactly to w_b * r_b - w_a * r_a, so over all groups they sum to the total change. That is
checked on every call and a mismatch raises ``ReconciliationError``. A group present in only one period takes its
rate from the period it has, so its whole contribution is mix. This shows where the change happened, not why.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from tools.db import fetch_with_timeout
from tools.errors import InvalidRequestError, ReconciliationError
from tools.evidence import evidence_id
from tools.metrics import (
    GRAIN_NOTES,
    METRICS,
    Grain,
    MetricFilters,
    MetricName,
    Period,
    build_select,
    grain_for,
    period_params,
)

Dimension = Literal["customer_state", "seller", "seller_state", "destination", "category"]
DIMENSION_COLUMNS = {
    "customer_state": "customer_state",
    "seller": "seller_id",
    "seller_state": "seller_state",
    "destination": "destination",
    "category": "category",
}
RECONCILIATION_TOLERANCE = 1e-6
OTHER_GROUP = "all_other"
BASE_LABELS = {
    "SUM(is_delivered)": "delivered orders",
    "COUNT(review_score)": "reviewed orders",
    "COUNT(*)": "orders",
    "SUM(CASE WHEN is_late = 1 THEN 1 ELSE 0 END)": "late orders",
}
EXPLANATION = (
    "mix_effect: change from the group's share of the base moving. rate_effect: change from the rate moving within "
    "the group. Per group they sum to contribution, and all contributions sum to the total change. Where, not why."
)


class ExplainRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric: MetricName
    period_a: Period
    period_b: Period
    dimension: Dimension
    filters: MetricFilters = MetricFilters()
    top_n: int = Field(default=8, ge=1, le=30)


class Contribution(BaseModel):
    group: str
    base_a: float
    base_b: float
    share_a: float = Field(description="Percent of the period's base.")
    share_b: float
    rate_a: float | None
    rate_b: float | None
    mix_effect: float
    rate_effect: float
    contribution: float


class ExplainTotal(BaseModel):
    value_a: float | None
    value_b: float | None
    change: float | None
    mix_effect: float
    rate_effect: float


class ExplainResult(BaseModel):
    evidence_id: str
    metric: MetricName
    unit: str
    change_unit: str
    base_label: str
    period_a: Period
    period_b: Period
    filters: MetricFilters
    dimension: Dimension
    grain: Grain
    grain_note: str
    total: ExplainTotal
    contributions: list[Contribution]
    groups_total: int
    groups_rising: int = Field(description="Groups whose contribution raised the rate.")
    groups_falling: int
    largest_group_share_of_change: float | None = Field(
        description="The largest single group's contribution as a percent of the total change."
    )
    explanation: str
    no_data: bool
    sql: str
    params_a: list[str]
    params_b: list[str]


@dataclass
class _Sums:
    numerator: float
    denominator: float


def _fetch(
    connection: sqlite3.Connection, request: ExplainRequest, period: Period, grain: Grain
) -> tuple[dict[str, _Sums], str, list[str]]:
    definition = METRICS[request.metric]
    columns = (
        f"{DIMENSION_COLUMNS[request.dimension]} AS grp, {definition.numerator} AS num, {definition.denominator} AS den"
    )
    sql, filter_params = build_select(columns, grain, request.filters, True)
    params = period_params(period, filter_params)
    _, rows = fetch_with_timeout(connection, sql, params)
    sums = {str(row[0]): _Sums(float(row[1] or 0), float(row[2] or 0)) for row in rows if row[0] is not None}
    return sums, sql, params


def _rate(sums: _Sums | None, scale: float) -> float | None:
    return scale * sums.numerator / sums.denominator if sums and sums.denominator else None


def _contribution(group: str, a: _Sums | None, b: _Sums | None, total_a: float, total_b: float, scale: float) -> dict:
    rate_a, rate_b = _rate(a, scale), _rate(b, scale)
    rate_a = rate_a if rate_a is not None else rate_b  # absent in a period: whole contribution is mix
    rate_b = rate_b if rate_b is not None else rate_a
    weight_a = (a.denominator / total_a) if a and total_a else 0.0
    weight_b = (b.denominator / total_b) if b and total_b else 0.0
    assert rate_a is not None and rate_b is not None
    mix = (weight_b - weight_a) * (rate_a + rate_b) / 2
    rate = (weight_a + weight_b) / 2 * (rate_b - rate_a)
    return {
        "group": group,
        "base_a": a.denominator if a else 0.0,
        "base_b": b.denominator if b else 0.0,
        "share_a": 100 * weight_a,
        "share_b": 100 * weight_b,
        "rate_a": _rate(a, scale),
        "rate_b": _rate(b, scale),
        "mix_effect": mix,
        "rate_effect": rate,
        "contribution": mix + rate,
    }


def _rounded(row: dict[str, Any]) -> Contribution:
    rounded = {key: round(value, 4) if isinstance(value, float) else value for key, value in row.items()}
    return Contribution.model_validate(rounded)


def explain_rate_change(connection: sqlite3.Connection, request: ExplainRequest) -> ExplainResult:
    definition = METRICS[request.metric]
    if definition.denominator is None:
        raise InvalidRequestError(f"{request.metric} is a total, not a rate; use compare_periods to break it down.")
    if request.period_a == request.period_b:
        raise InvalidRequestError("period_a and period_b are the same, so there is nothing to explain.")
    grain = grain_for(request.metric, request.filters, request.dimension)
    sums_a, sql, params_a = _fetch(connection, request, request.period_a, grain)
    sums_b, _, params_b = _fetch(connection, request, request.period_b, grain)
    total_a = sum(item.denominator for item in sums_a.values())
    total_b = sum(item.denominator for item in sums_b.values())
    value_a = definition.scale * sum(item.numerator for item in sums_a.values()) / total_a if total_a else None
    value_b = definition.scale * sum(item.numerator for item in sums_b.values()) / total_b if total_b else None
    rows = [
        _contribution(group, sums_a.get(group), sums_b.get(group), total_a, total_b, definition.scale)
        for group in sorted(sums_a.keys() | sums_b.keys())
        if (sums_a.get(group) and sums_a[group].denominator) or (sums_b.get(group) and sums_b[group].denominator)
    ]
    change = value_b - value_a if value_a is not None and value_b is not None else None
    if change is not None and abs(sum(row["contribution"] for row in rows) - change) > RECONCILIATION_TOLERANCE:
        raise ReconciliationError("The contributions do not sum to the total change, so they are not reported.")
    rows.sort(key=lambda row: (-abs(row["contribution"]), row["group"]))
    shown = [_rounded(row) for row in rows[: request.top_n]]
    rest = rows[request.top_n :]
    if rest:
        shown.append(
            _rounded(
                {
                    "group": OTHER_GROUP,
                    "base_a": sum(row["base_a"] for row in rest),
                    "base_b": sum(row["base_b"] for row in rest),
                    "share_a": sum(row["share_a"] for row in rest),
                    "share_b": sum(row["share_b"] for row in rest),
                    "rate_a": None,
                    "rate_b": None,
                    "mix_effect": sum(row["mix_effect"] for row in rest),
                    "rate_effect": sum(row["rate_effect"] for row in rest),
                    "contribution": sum(row["contribution"] for row in rest),
                }
            )
        )
    return ExplainResult(
        evidence_id=evidence_id("explain_rate_change", request.model_dump(mode="json")),
        metric=request.metric,
        unit=definition.unit,
        change_unit="percentage points" if definition.unit == "percent" else definition.unit,
        base_label=BASE_LABELS.get(definition.denominator, "base"),
        period_a=request.period_a,
        period_b=request.period_b,
        filters=request.filters,
        dimension=request.dimension,
        grain=grain,
        grain_note=GRAIN_NOTES[grain],
        total=ExplainTotal(
            value_a=None if value_a is None else round(value_a, 4),
            value_b=None if value_b is None else round(value_b, 4),
            change=None if change is None else round(change, 4),
            mix_effect=round(sum(row["mix_effect"] for row in rows), 4),
            rate_effect=round(sum(row["rate_effect"] for row in rows), 4),
        ),
        contributions=shown,
        groups_total=len(rows),
        groups_rising=sum(1 for row in rows if row["contribution"] > 0),
        groups_falling=sum(1 for row in rows if row["contribution"] < 0),
        largest_group_share_of_change=(
            round(100 * abs(rows[0]["contribution"]) / abs(change), 2) if rows and change else None
        ),
        explanation=EXPLANATION,
        no_data=value_a is None and value_b is None,
        sql=sql,
        params_a=params_a,
        params_b=params_b,
    )
