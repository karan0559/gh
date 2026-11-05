"""Tests for the metric layer. Expected values come from raw SQL written differently from the tool."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tools.db import fetch_with_timeout
from tools.errors import InvalidRequestError, QueryTimeoutError
from tools.metrics import (
    ComparisonRequest,
    MetricFilters,
    MetricRequest,
    Period,
    compare_periods,
    compute_metric,
)

Q2_2026 = Period.quarter(2026, 2)
Q3_2026 = Period.quarter(2026, 3)
TOLERANCE_INR = 0.01

# Order-level, not line-level like the tool, so a shared mistake is unlikely.
RAW_ORDERS = """
    SELECT o.*,
           COALESCE((SELECT SUM(x.refund_amount) FROM returns x WHERE x.order_id = o.order_id), 0) AS refund
    FROM orders o
    WHERE o.status = 'completed'
      AND NOT EXISTS (
          SELECT 1 FROM orders d
          WHERE d.order_ref = o.order_ref AND d.status = 'completed' AND d.order_id < o.order_id
      )
      AND o.order_date BETWEEN ? AND ?
"""


def raw_period(period: Period) -> tuple[str, str]:
    return period.start.isoformat(), period.end.isoformat()


def raw_value(conn, select: str, period: Period, where: str = "1 = 1", params: tuple = ()) -> float | None:
    sql = f"SELECT {select} FROM ({RAW_ORDERS}) WHERE {where}"
    return conn.execute(sql, (*raw_period(period), *params)).fetchone()[0]


def metric(ro_conn, name: str, period: Period = Q2_2026, group_by=None, **filters):
    request = MetricRequest(metric=name, period=period, filters=MetricFilters(**filters), group_by=group_by)
    return compute_metric(ro_conn, request)


@pytest.mark.parametrize(
    ("name", "select"),
    [
        ("gross_revenue", "SUM(revenue)"),
        ("net_revenue", "SUM(revenue - discount_amount - refund)"),
        ("order_count", "COUNT(*)"),
        ("aov", "SUM(revenue - discount_amount - refund) * 1.0 / COUNT(*)"),
    ],
)
def test_order_level_metrics_match_raw_sql(ro_conn, db_conn, name, select):
    result = metric(ro_conn, name, region="North")
    expected = raw_value(db_conn, select, Q2_2026, "region_id = 1")
    assert result.value == pytest.approx(expected, abs=TOLERANCE_INR)


def test_net_revenue_matches_committed_truth(ro_conn, truth):
    assert metric(ro_conn, "net_revenue", region="North").value == truth["north_q2_2026_net_revenue"]
    assert metric(ro_conn, "net_revenue", Q3_2026, region="North").value == truth["north_q3_2026_net_revenue"]


def test_revenue_column_is_gross_not_net(ro_conn):
    """The orders.revenue naming trap: gross and net must differ by discounts and refunds."""
    gross = metric(ro_conn, "gross_revenue", region="North").value
    net = metric(ro_conn, "net_revenue", region="North").value
    assert gross > net


def test_duplicates_and_cancelled_orders_are_excluded(ro_conn, db_conn):
    every_row = db_conn.execute(
        "SELECT COUNT(*) FROM orders WHERE order_date BETWEEN ? AND ?", raw_period(Q2_2026)
    ).fetchone()[0]
    assert metric(ro_conn, "order_count").value < every_row
    expected = raw_value(db_conn, "COUNT(*)", Q2_2026)
    assert metric(ro_conn, "order_count").value == expected


def test_refunds_use_the_order_date_not_the_return_date(ro_conn, db_conn):
    """A return dated in Q3 for a Q2 order must still lower Q2 net revenue."""
    crossing = db_conn.execute(
        """
        SELECT COUNT(*) FROM returns x JOIN orders o ON o.order_id = x.order_id
        WHERE o.order_date BETWEEN '2026-04-01' AND '2026-06-30' AND x.return_date > '2026-06-30'
        """
    ).fetchone()[0]
    assert crossing > 0
    expected = raw_value(db_conn, "SUM(revenue - discount_amount - refund)", Q2_2026)
    assert metric(ro_conn, "net_revenue").value == pytest.approx(expected, abs=TOLERANCE_INR)


def test_region_groups_sum_to_total_and_report_unassigned(ro_conn, db_conn):
    result = metric(ro_conn, "net_revenue", group_by="region")
    groups = {row.group: row.value for row in result.rows}
    assert set(groups) == {"North", "South", "East", "West", "unassigned"}
    assert sum(groups.values()) == pytest.approx(result.value, abs=TOLERANCE_INR)
    expected = raw_value(db_conn, "SUM(revenue - discount_amount - refund)", Q2_2026, "region_id IS NULL")
    assert groups["unassigned"] == pytest.approx(expected, abs=TOLERANCE_INR)
    assert result.unassigned_value == groups["unassigned"]


def test_unassigned_is_not_reported_for_a_named_region(ro_conn):
    assert metric(ro_conn, "net_revenue", region="North").unassigned_value is None


def test_unassigned_can_be_selected_as_a_filter(ro_conn, db_conn):
    expected = raw_value(db_conn, "COUNT(*)", Q2_2026, "region_id IS NULL")
    assert metric(ro_conn, "order_count", region="unassigned").value == expected


@pytest.mark.parametrize("group_by", ["region", "category", "product", "channel", "segment", "customer"])
def test_net_revenue_groups_reconcile_to_total_for_every_grouping(ro_conn, group_by):
    result = metric(ro_conn, "net_revenue", group_by=group_by)
    assert result.rows
    assert sum(row.value for row in result.rows) == pytest.approx(result.value, abs=1.0)


def test_product_group_matches_raw_line_level_sql(ro_conn, db_conn):
    result = metric(ro_conn, "net_revenue", group_by="product", region="North")
    groups = {row.group: row.value for row in result.rows}
    clean_ids = f"SELECT order_id FROM ({RAW_ORDERS}) WHERE region_id = 1"
    sold = db_conn.execute(
        f"""
        SELECT SUM(line_gross - line_discount) FROM order_items
        WHERE product_id = 'P-26' AND order_id IN ({clean_ids})
        """,
        raw_period(Q2_2026),
    ).fetchone()[0]
    refunded = db_conn.execute(
        f"SELECT COALESCE(SUM(refund_amount), 0) FROM returns WHERE product_id = 'P-26' AND order_id IN ({clean_ids})",
        raw_period(Q2_2026),
    ).fetchone()[0]
    assert groups["P-26"] == pytest.approx(sold - refunded, abs=TOLERANCE_INR)


def test_channel_and_segment_filters_match_raw_sql(ro_conn, db_conn):
    online = raw_value(db_conn, "SUM(revenue)", Q2_2026, "channel_id = 1")
    assert metric(ro_conn, "gross_revenue", channel="online").value == pytest.approx(online, abs=TOLERANCE_INR)
    b2b = raw_value(
        db_conn,
        "SUM(revenue)",
        Q2_2026,
        "customer_id IN (SELECT customer_id FROM customers WHERE segment = 'b2b')",
    )
    assert metric(ro_conn, "gross_revenue", segment="b2b").value == pytest.approx(b2b, abs=TOLERANCE_INR)


def test_category_filter_matches_raw_sql(ro_conn, db_conn):
    clean_ids = f"SELECT order_id FROM ({RAW_ORDERS})"
    expected = db_conn.execute(
        f"""
        SELECT SUM(i.line_gross) FROM order_items i JOIN products p ON p.product_id = i.product_id
        WHERE p.category = 'Electronics' AND i.order_id IN ({clean_ids})
        """,
        raw_period(Q2_2026),
    ).fetchone()[0]
    assert metric(ro_conn, "gross_revenue", category="Electronics").value == pytest.approx(expected, abs=TOLERANCE_INR)


def test_return_rate_matches_raw_sql_and_shows_the_defect(ro_conn, db_conn):
    window = Period(start="2026-08-01", end="2026-09-30")
    clean_ids = f"SELECT order_id FROM ({RAW_ORDERS}) WHERE region_id = 1"
    lines = db_conn.execute(
        f"SELECT COUNT(*) FROM order_items WHERE product_id = 'P-16' AND order_id IN ({clean_ids})",
        raw_period(window),
    ).fetchone()[0]
    returned = db_conn.execute(
        f"SELECT COUNT(*) FROM returns WHERE product_id = 'P-16' AND order_id IN ({clean_ids})",
        raw_period(window),
    ).fetchone()[0]
    result = metric(ro_conn, "return_rate", window, region="North", product_id="P-16")
    assert result.value == pytest.approx(returned / lines, abs=1e-6)
    assert result.value > 0.20
    assert metric(ro_conn, "return_rate", Q2_2026, region="North", product_id="P-16").value < 0.10


def test_empty_period_reports_no_data_not_zero(ro_conn):
    result = metric(ro_conn, "net_revenue", Period(start="2030-01-01", end="2030-03-31"), group_by="region")
    assert result.no_data is True
    assert result.value is None
    assert result.rows == []


def test_result_carries_evidence_and_exact_query(ro_conn):
    first = metric(ro_conn, "net_revenue", region="North")
    second = metric(ro_conn, "net_revenue", region="North")
    other = metric(ro_conn, "net_revenue", region="South")
    assert first.evidence_id.startswith("compute_metric#")
    assert first.evidence_id == second.evidence_id
    assert first.evidence_id != other.evidence_id
    assert "clean_orders" in first.sql
    assert first.params == ["2026-04-01", "2026-06-30", "North"]


def test_filter_values_are_bound_as_parameters_not_joined_into_sql(ro_conn):
    hostile = "x' OR '1'='1"
    result = metric(ro_conn, "net_revenue", category=hostile)
    assert result.no_data is True
    assert hostile not in result.sql


@pytest.mark.parametrize(
    "bad",
    [
        {"metric": "customer_lifetime_value", "period": Q2_2026},
        {"metric": "net_revenue", "period": Q2_2026, "group_by": "email"},
        {"metric": "net_revenue", "period": Q2_2026, "filters": {"region": "Atlantis"}},
        {"metric": "net_revenue", "period": Q2_2026, "filters": {"product_id": "P-01' OR 1=1"}},
        {"metric": "net_revenue", "period": Q2_2026, "surprise": 1},
    ],
)
def test_unknown_inputs_are_rejected(bad):
    with pytest.raises(ValidationError):
        MetricRequest(**bad)


def test_period_rejects_reversed_dates():
    with pytest.raises(ValidationError):
        Period(start="2026-06-30", end="2026-04-01")


def test_quarter_dates():
    assert Period.quarter(2026, 3) == Period(start="2026-07-01", end="2026-09-30")
    assert Period.quarter(2026, 4) == Period(start="2026-10-01", end="2026-12-31")


def test_compare_periods_total_and_groups(ro_conn, truth):
    result = compare_periods(
        ro_conn,
        ComparisonRequest(
            metric="net_revenue",
            period_a=Q2_2026,
            period_b=Q3_2026,
            filters=MetricFilters(region="North"),
            group_by="channel",
        ),
    )
    assert result.total.value_a == truth["north_q2_2026_net_revenue"]
    assert result.total.value_b == truth["north_q3_2026_net_revenue"]
    assert result.total.pct_change == pytest.approx(truth["north_drop_pct"], abs=0.001)
    assert result.evidence_id.startswith("compare_periods#")
    assert {row.group for row in result.rows} == {"online", "store", "marketplace", "direct"}
    assert sum(row.change for row in result.rows) == pytest.approx(result.total.change, abs=0.05)


def test_compare_periods_treats_a_missing_group_as_zero(ro_conn):
    """CU-B001 has no Q3 orders, so its change is its whole Q2 revenue."""
    result = compare_periods(
        ro_conn,
        ComparisonRequest(
            metric="net_revenue",
            period_a=Q2_2026,
            period_b=Q3_2026,
            filters=MetricFilters(region="North"),
            group_by="customer",
        ),
    )
    churned = next(row for row in result.rows if row.group == "CU-B001")
    assert churned.value_b == 0.0
    assert churned.change == -churned.value_a
    assert churned.pct_change == -100.0


def test_compare_periods_rejects_identical_periods(ro_conn):
    with pytest.raises(InvalidRequestError):
        compare_periods(ro_conn, ComparisonRequest(metric="aov", period_a=Q2_2026, period_b=Q2_2026))


def test_timeout_stops_a_slow_query(ro_conn):
    with pytest.raises(QueryTimeoutError):
        fetch_with_timeout(ro_conn, "SELECT COUNT(*) FROM order_items a, order_items b", timeout_seconds=0.05)
    # The handler is cleared, so the connection still works.
    assert fetch_with_timeout(ro_conn, "SELECT 1")[1][0][0] == 1


def test_metric_queries_finish_well_inside_the_tool_timeout(ro_conn):
    import time

    started = time.perf_counter()
    metric(ro_conn, "net_revenue", group_by="customer")
    assert time.perf_counter() - started < 5.0
