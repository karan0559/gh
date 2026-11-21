"""check_delivery_stage on the fixture, against raw SQL over the raw orders and items tables."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tools.delivery import DeliveryStageRequest, check_delivery_stage
from tools.errors import InvalidRequestError
from tools.metrics import Period

WINDOW = Period(start="2017-01-01", end="2018-08-31")
RAW = """
    WITH single AS (
        SELECT order_id, MAX(shipping_limit_date) AS limit_date FROM order_items
        GROUP BY order_id HAVING COUNT(DISTINCT seller_id) = 1
    )
    SELECT COUNT(*),
           100.0 * SUM(o.order_delivered_carrier_date > s.limit_date) / COUNT(*),
           AVG(julianday(o.order_delivered_customer_date) - julianday(o.order_delivered_carrier_date))
    FROM orders o JOIN single s ON s.order_id = o.order_id JOIN customers c ON c.customer_id = o.customer_id
    WHERE o.order_status = 'delivered' AND o.order_delivered_customer_date IS NOT NULL
      AND date(o.order_purchase_timestamp) BETWEEN ? AND ? AND c.customer_state = ?
"""


def stage(conn, **kwargs):
    return check_delivery_stage(conn, DeliveryStageRequest(period=WINDOW, **kwargs))


def test_state_rows_match_raw_sql(olist_ro, olist_conn):
    result = stage(olist_ro, group_by="customer_state", states=["RJ", "SP"])
    rows = {row.group: row for row in result.rows}
    assert set(rows) == {"RJ", "SP"}
    for state, row in rows.items():
        delivered, hand_over, leg = olist_conn.execute(RAW, ("2017-01-01", "2018-08-31", state)).fetchone()
        assert row.delivered == delivered
        assert row.late_hand_over_pct == pytest.approx(hand_over, abs=1e-3)
        assert row.avg_carrier_leg_days == pytest.approx(leg, abs=0.01)


def test_fixture_transit_pattern_is_visible(olist_ro):
    """The fixture gives RJ a slower transit leg and no slower hand-over; the tool must show exactly that."""
    rows = {row.group: row for row in stage(olist_ro, group_by="customer_state", states=["RJ", "SP"]).rows}
    assert rows["RJ"].avg_carrier_leg_days > rows["SP"].avg_carrier_leg_days + 3
    assert abs(rows["RJ"].late_hand_over_pct - rows["SP"].late_hand_over_pct) < 10


def test_slow_seller_hands_over_late(olist_ro):
    from data.olist_fixture import SLOW_SELLER, hex_id

    rows = {row.group: row for row in stage(olist_ro, group_by="seller", top_n=30).rows}
    slow = rows[hex_id("seller", SLOW_SELLER)]
    others = [row.late_hand_over_pct for group, row in rows.items() if group != hex_id("seller", SLOW_SELLER)]
    assert slow.late_hand_over_pct > max(others)


def test_total_population_is_single_seller_delivered_orders(olist_ro, olist_conn):
    expected = olist_conn.execute(
        "SELECT COUNT(*) FROM order_facts WHERE is_delivered = 1 AND seller_count = 1"
        " AND purchase_date BETWEEN '2017-01-01' AND '2018-08-31'"
    ).fetchone()[0]
    result = stage(olist_ro)
    assert result.total.delivered == expected
    assert "single seller" in result.population
    assert 0 <= result.total.late_orders_with_late_hand_over_pct <= 100


def test_bad_states_are_refused(olist_ro):
    with pytest.raises(InvalidRequestError):
        stage(olist_ro, states=["R'"])
    with pytest.raises(ValidationError):
        DeliveryStageRequest(period=WINDOW, group_by="product")


def test_states_are_bound_as_parameters(olist_ro):
    result = stage(olist_ro, states=["rj"])
    assert result.states == ["RJ"] and "RJ" in result.params and "'RJ'" not in result.sql
