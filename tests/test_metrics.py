"""Metric layer tests on the Olist-format fixture. Expected values come from raw SQL over the RAW tables (orders,
customers, order_items, order_reviews), written independently of order_facts and of the tool's expressions."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tools.db import fetch_with_timeout
from tools.errors import InvalidRequestError, QueryTimeoutError
from tools.metrics import (
    METRICS,
    ComparisonRequest,
    MetricFilters,
    MetricRequest,
    Period,
    compare_periods,
    compute_metric,
)

WINDOW = Period(start="2017-01-01", end="2018-08-31")
Q4_2017 = Period.quarter(2017, 4)
Q1_2018 = Period.quarter(2018, 1)

# Lateness straight from the raw orders: delivered status with a date, compared by calendar date.
RAW_LATE = """
    SELECT COUNT(*), SUM(date(o.order_delivered_customer_date) > date(o.order_estimated_delivery_date))
    FROM orders o JOIN customers c ON c.customer_id = o.customer_id
    WHERE o.order_status = 'delivered' AND o.order_delivered_customer_date IS NOT NULL
      AND date(o.order_purchase_timestamp) BETWEEN ? AND ? {extra}
"""


def raw_late_rate(conn, period: Period, extra: str = "", params: tuple = ()) -> tuple[int, float]:
    delivered, late = conn.execute(
        RAW_LATE.format(extra=extra), (period.start.isoformat(), period.end.isoformat(), *params)
    ).fetchone()
    return delivered, 100.0 * late / delivered


def metric(conn, name: str, period: Period = WINDOW, **kwargs):
    return compute_metric(conn, MetricRequest(metric=name, period=period, **kwargs))


def test_every_metric_runs_and_reports_its_unit(olist_ro):
    for name, definition in METRICS.items():
        result = metric(olist_ro, name)
        assert result.unit == definition.unit
        assert result.value is not None, name
        assert result.evidence_id.startswith("compute_metric#")


def test_late_delivery_rate_matches_raw_sql(olist_ro, olist_conn):
    delivered, rate = raw_late_rate(olist_conn, WINDOW)
    result = metric(olist_ro, "late_delivery_rate")
    assert result.delivered == delivered
    assert result.value == pytest.approx(rate, abs=1e-3)
    assert result.grain == "order"


def test_on_time_and_late_add_up_to_100(olist_ro):
    late = metric(olist_ro, "late_delivery_rate").value
    on_time = metric(olist_ro, "on_time_rate").value
    assert late + on_time == pytest.approx(100.0, abs=1e-3)


def test_state_filter_and_grouping_match_raw_sql(olist_ro, olist_conn):
    _, rj_rate = raw_late_rate(olist_conn, WINDOW, "AND c.customer_state = ?", ("RJ",))
    assert metric(olist_ro, "late_delivery_rate", filters=MetricFilters(customer_state="RJ")).value == pytest.approx(
        rj_rate, abs=1e-3
    )
    grouped = metric(olist_ro, "late_delivery_rate", group_by="customer_state")
    by_state = {row.group: row.value for row in grouped.rows}
    assert by_state["RJ"] == pytest.approx(rj_rate, abs=1e-3)
    assert [row.value for row in grouped.rows] == sorted((row.value for row in grouped.rows), reverse=True)


def test_avg_review_score_uses_the_latest_review_and_skips_unreviewed_orders(olist_ro, olist_conn):
    expected = olist_conn.execute(
        """
        SELECT AVG(score) FROM (
            SELECT r.review_score AS score, ROW_NUMBER() OVER (PARTITION BY r.order_id
                   ORDER BY r.review_creation_date DESC, r.review_answer_timestamp DESC, r.review_id DESC) AS rn
            FROM order_reviews r JOIN orders o ON o.order_id = r.order_id
            WHERE date(o.order_purchase_timestamp) BETWEEN ? AND ?
        ) WHERE rn = 1
        """,
        (WINDOW.start.isoformat(), WINDOW.end.isoformat()),
    ).fetchone()[0]
    assert metric(olist_ro, "avg_review_score").value == pytest.approx(expected, abs=1e-4)


def test_cancellation_rate_counts_canceled_and_unavailable(olist_ro, olist_conn):
    total, cancelled = olist_conn.execute(
        "SELECT COUNT(*), SUM(order_status IN ('canceled', 'unavailable')) FROM orders"
        " WHERE date(order_purchase_timestamp) BETWEEN ? AND ?",
        (WINDOW.start.isoformat(), WINDOW.end.isoformat()),
    ).fetchone()
    assert metric(olist_ro, "cancellation_rate").value == pytest.approx(100.0 * cancelled / total, abs=1e-3)
    assert metric(olist_ro, "order_count").value == total


def test_gmv_and_freight_share_use_delivered_orders(olist_ro, olist_conn):
    price, freight = olist_conn.execute(
        """
        SELECT SUM(i.price), SUM(i.freight_value) FROM order_items i JOIN orders o ON o.order_id = i.order_id
        WHERE o.order_status = 'delivered' AND o.order_delivered_customer_date IS NOT NULL
          AND date(o.order_purchase_timestamp) BETWEEN ? AND ?
        """,
        (WINDOW.start.isoformat(), WINDOW.end.isoformat()),
    ).fetchone()
    assert metric(olist_ro, "gmv").value == pytest.approx(price, abs=0.01)
    assert metric(olist_ro, "freight_share").value == pytest.approx(100.0 * freight / (price + freight), abs=1e-3)


def test_seller_questions_use_the_order_seller_grain(olist_ro, olist_conn):
    seller = olist_conn.execute("SELECT seller_id FROM sellers ORDER BY seller_id LIMIT 1").fetchone()[0]
    delivered, late = olist_conn.execute(
        """
        SELECT COUNT(DISTINCT o.order_id),
               COUNT(DISTINCT CASE WHEN date(o.order_delivered_customer_date) > date(o.order_estimated_delivery_date)
                     THEN o.order_id END)
        FROM orders o JOIN order_items i ON i.order_id = o.order_id
        WHERE i.seller_id = ? AND o.order_status = 'delivered' AND o.order_delivered_customer_date IS NOT NULL
          AND date(o.order_purchase_timestamp) BETWEEN ? AND ?
        """,
        (seller, WINDOW.start.isoformat(), WINDOW.end.isoformat()),
    ).fetchone()
    result = metric(olist_ro, "late_delivery_rate", filters=MetricFilters(seller_id=seller))
    assert result.grain == "order_seller"
    assert "counts for both" in result.grain_note
    assert result.value == pytest.approx(100.0 * late / delivered, abs=1e-3)


def test_min_delivered_and_top_n(olist_ro):
    everything = metric(olist_ro, "late_delivery_rate", group_by="seller", top_n=100)
    busy = metric(olist_ro, "late_delivery_rate", group_by="seller", min_delivered=250, top_n=3)
    assert len(busy.rows) <= 3
    assert all(row.delivered >= 250 for row in busy.rows)
    assert busy.rows_total + busy.groups_below_minimum == everything.rows_total
    assert busy.min_delivered == 250


def test_time_groups_are_in_date_order(olist_ro):
    rows = metric(olist_ro, "late_delivery_rate", group_by="quarter").rows
    assert [row.group for row in rows] == sorted(row.group for row in rows)
    assert rows[0].group == "2017-Q1" and rows[-1].group == "2018-Q3"


def test_late_hand_over_rate_needs_seller_grain(olist_ro, olist_conn):
    result = metric(olist_ro, "late_hand_over_rate")
    assert result.grain == "order_seller"
    assert 0 < result.value < 100


def test_compare_periods_change_is_b_minus_a_in_points(olist_ro, olist_conn):
    _, rate_a = raw_late_rate(olist_conn, Q4_2017)
    _, rate_b = raw_late_rate(olist_conn, Q1_2018)
    result = compare_periods(
        olist_ro, ComparisonRequest(metric="late_delivery_rate", period_a=Q4_2017, period_b=Q1_2018)
    )
    assert result.change_unit == "percentage points"
    assert result.total.change == pytest.approx(rate_b - rate_a, abs=1e-3)
    assert result.total.pct_change == pytest.approx((rate_b - rate_a) / rate_a * 100, abs=1e-2)


def test_compare_periods_by_state(olist_ro):
    result = compare_periods(
        olist_ro,
        ComparisonRequest(metric="late_delivery_rate", period_a=Q4_2017, period_b=Q1_2018, group_by="customer_state"),
    )
    changes = [abs(row.change) for row in result.rows if row.change is not None]
    assert changes == sorted(changes, reverse=True)
    assert {row.group for row in result.rows} <= {"SP", "RJ", "MG", "RS", "PR", "BA"}


def test_no_data_is_reported_not_zero(olist_ro):
    result = metric(olist_ro, "late_delivery_rate", period=Period(start="2015-01-01", end="2015-03-31"))
    assert result.no_data and result.value is None and result.delivered == 0


def test_same_periods_are_refused(olist_ro):
    with pytest.raises(InvalidRequestError):
        compare_periods(olist_ro, ComparisonRequest(metric="order_count", period_a=Q1_2018, period_b=Q1_2018))


@pytest.mark.parametrize(
    "bad",
    [
        {"metric": "net_revenue"},
        {"filters": {"customer_state": "XX"}},
        {"filters": {"seller_id": "not-a-seller"}},
        {"filters": {"region": "North"}},
        {"group_by": "product"},
        {"top_n": 0},
        {"period": {"start": "2018-03-01", "end": "2018-01-01"}},
    ],
)
def test_invalid_requests_are_rejected(bad):
    base = {"metric": "late_delivery_rate", "period": {"start": "2018-01-01", "end": "2018-03-31"}}
    with pytest.raises(ValidationError):
        MetricRequest.model_validate({**base, **bad})


def test_filter_values_are_bound_not_interpolated(olist_ro):
    result = metric(olist_ro, "order_count", filters=MetricFilters(customer_state="RJ"))
    assert "RJ" not in result.sql and "RJ" in result.params


def test_slow_query_times_out(olist_ro):
    with pytest.raises(QueryTimeoutError):
        fetch_with_timeout(
            olist_ro,
            "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n) SELECT COUNT(*) FROM n",
            timeout_seconds=0.05,
        )
