"""check_evidence against independent raw SQL. Expected values come from plain queries, not from the tool."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tools.checks import CheckRequest, check_evidence
from tools.metrics import Period

Q2, Q3 = Period.quarter(2026, 2), Period.quarter(2026, 3)


def run(ro_conn, check: str, **kwargs):
    result = check_evidence(ro_conn, CheckRequest(check=check, period_a=Q2, period_b=Q3, **kwargs))
    return [dict(zip(result.columns, row)) for row in result.rows], result


def test_stock_flags_a_stockout_only_when_sales_stopped(ro_conn, db_conn):
    rows, result = run(ro_conn, "stock", region="North")
    by_product = {row["product_id"]: row for row in rows}
    zero_weeks = db_conn.execute(
        "SELECT COUNT(*) FROM inventory_weekly WHERE product_id = 'P-26' AND region_id = 1 AND stock_on_hand = 0 "
        "AND week_start BETWEEN '2026-07-01' AND '2026-09-30'"
    ).fetchone()[0]
    assert by_product["P-26"]["zero_stock_weeks"] == zero_weeks == 5
    assert by_product["P-26"]["stockout"] == 1
    kept_selling = [row for row in rows if row["lines_sold_in_zero_weeks"] > 0]
    assert kept_selling, "the noise this flag exists for should be present"
    assert all(row["stockout"] == 0 for row in kept_selling)
    assert result.evidence_id.startswith("check_evidence#")


def test_stock_can_be_limited_to_products(ro_conn):
    rows, _ = run(ro_conn, "stock", region="North", product_ids=["P-26"])
    assert [row["product_id"] for row in rows] == ["P-26"]


def test_returns_count_by_reason_and_period(ro_conn, db_conn):
    rows, _ = run(ro_conn, "returns", region="North", product_ids=["P-16"])
    top = rows[0]
    expected_b = db_conn.execute(
        "SELECT COUNT(*) FROM returns x JOIN orders o ON o.order_id = x.order_id WHERE x.product_id = 'P-16' "
        "AND x.reason = 'defective_batch' AND o.region_id = 1 AND o.status = 'completed' "
        "AND o.order_date BETWEEN '2026-07-01' AND '2026-09-30'"
    ).fetchone()[0]
    assert (top["reason"], top["returns_b"]) == ("defective_batch", expected_b)
    assert top["returns_b"] > top["returns_a"]


def test_last_orders_flag_a_customer_who_stopped(ro_conn, db_conn):
    rows, _ = run(ro_conn, "last_orders", customer_ids=["CU-B001"])
    expected = db_conn.execute(
        "SELECT MAX(order_date) FROM orders WHERE customer_id = 'CU-B001' AND status = 'completed'"
    ).fetchone()[0]
    assert rows[0]["last_order"] == expected
    assert (rows[0]["orders_b"], rows[0]["stopped"]) == (0, 1)


def test_campaigns_that_ended_between_the_periods(ro_conn):
    rows, _ = run(ro_conn, "campaigns", region="North")
    ended = {row["campaign_id"]: row for row in rows}
    assert ended["C-03"]["end_date"] == "2026-06-30"
    assert all(Q2.start.isoformat() <= row["end_date"] < Q3.start.isoformat() for row in rows)


def test_without_a_region_filter_each_region_stays_separate(ro_conn):
    """Found in a real run: the model left out the region, which must not merge regions together."""
    rows, _ = run(ro_conn, "stock", product_ids=["P-26"])
    north = [row for row in rows if row["region"] == "North"]
    assert len(north) == 1 and north[0]["stockout"] == 1
    assert all(row["region"] for row in rows)


def test_periods_can_be_written_as_text(ro_conn):
    request = CheckRequest(check="campaigns", period_a="2026-04-01..2026-06-30", period_b="2026-07-01..2026-09-30")
    assert (request.period_a, request.period_b) == (Q2, Q3)


def test_a_region_with_nothing_found_is_no_data(ro_conn):
    rows, result = run(ro_conn, "stock", region="North", product_ids=["P-01"])
    assert rows == [] and result.no_data


@pytest.mark.parametrize(
    "kwargs",
    [
        {"check": "last_orders"},
        {"check": "stock", "product_ids": ["P-26'; DROP TABLE orders; --"]},
        {"check": "last_orders", "customer_ids": ["x"]},
        {"check": "stock", "period_a": Q3, "period_b": Q2},
        {"check": "notes"},
        {"check": "stock", "product_ids": [f"P-{i:02d}" for i in range(25)]},
    ],
)
def test_bad_requests_are_refused(kwargs):
    with pytest.raises(ValidationError):
        CheckRequest(**{"period_a": Q2, "period_b": Q3, **kwargs})
