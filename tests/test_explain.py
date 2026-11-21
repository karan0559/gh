"""explain_rate_change: the mix and rate effects must sum to the total change, checked against raw SQL."""

from __future__ import annotations

import sqlite3

import pytest

from tools.errors import InvalidRequestError, ReconciliationError
from tools.explain import OTHER_GROUP, ExplainRequest, explain_rate_change
from tools.metrics import Period

Q4_2017 = Period.quarter(2017, 4)
Q1_2018 = Period.quarter(2018, 1)


def explain(conn, **kwargs):
    args = {"metric": "late_delivery_rate", "period_a": Q4_2017, "period_b": Q1_2018, "dimension": "customer_state"}
    return explain_rate_change(conn, ExplainRequest(**{**args, **kwargs}))


def raw_rate(conn, period: Period) -> float:
    delivered, late = conn.execute(
        "SELECT COUNT(*), SUM(date(order_delivered_customer_date) > date(order_estimated_delivery_date)) FROM orders"
        " WHERE order_status = 'delivered' AND order_delivered_customer_date IS NOT NULL"
        " AND date(order_purchase_timestamp) BETWEEN ? AND ?",
        (period.start.isoformat(), period.end.isoformat()),
    ).fetchone()
    return 100.0 * late / delivered


@pytest.mark.parametrize("metric", ["late_delivery_rate", "low_review_rate", "avg_review_score", "cancellation_rate"])
@pytest.mark.parametrize("dimension", ["customer_state", "seller", "seller_state"])
def test_contributions_sum_to_the_total_change(olist_ro, metric, dimension):
    result = explain(olist_ro, metric=metric, dimension=dimension, top_n=3)
    total = result.total
    assert sum(row.contribution for row in result.contributions) == pytest.approx(total.change, abs=1e-3)
    assert total.mix_effect + total.rate_effect == pytest.approx(total.change, abs=1e-3)
    for row in result.contributions:
        assert row.mix_effect + row.rate_effect == pytest.approx(row.contribution, abs=2e-4)


def test_total_matches_raw_sql_at_order_grain(olist_ro, olist_conn):
    result = explain(olist_ro)
    assert result.grain == "order"
    assert result.total.value_a == pytest.approx(raw_rate(olist_conn, Q4_2017), abs=1e-3)
    assert result.total.value_b == pytest.approx(raw_rate(olist_conn, Q1_2018), abs=1e-3)


def test_shares_are_percent_of_the_base_and_sum_to_100(olist_ro):
    rows = explain(olist_ro, top_n=30).contributions
    assert sum(row.share_a for row in rows) == pytest.approx(100.0, abs=1e-3)
    assert sum(row.share_b for row in rows) == pytest.approx(100.0, abs=1e-3)


def test_the_rest_is_grouped_as_all_other(olist_ro):
    result = explain(olist_ro, dimension="seller", top_n=2)
    assert len(result.contributions) == 3 and result.contributions[-1].group == OTHER_GROUP
    assert result.groups_total > 2
    assert result.grain == "order_seller"


def test_a_group_in_only_one_period_is_all_mix(tmp_path):
    conn = sqlite3.connect(tmp_path / "tiny.db")
    conn.execute(
        "CREATE TABLE order_facts (purchase_date TEXT, customer_state TEXT, is_late INTEGER, is_delivered INTEGER)"
    )
    conn.executemany(
        "INSERT INTO order_facts VALUES (?, ?, ?, 1)",
        [("2018-01-05", "SP", 0), ("2018-01-06", "SP", 1), ("2018-04-05", "SP", 0), ("2018-04-06", "BA", 1)],
    )
    result = explain(conn, period_a=Period.quarter(2018, 1), period_b=Period.quarter(2018, 2))
    by_group = {row.group: row for row in result.contributions}
    assert by_group["BA"].rate_effect == 0 and by_group["BA"].mix_effect == pytest.approx(50.0)
    assert result.total.change == pytest.approx(0.0)


def test_totals_are_refused(olist_ro):
    with pytest.raises(InvalidRequestError):
        explain(olist_ro, metric="order_count")


def test_same_periods_are_refused(olist_ro):
    with pytest.raises(InvalidRequestError):
        explain(olist_ro, period_b=Q4_2017)


def test_reconciliation_failure_raises(olist_ro, monkeypatch):
    import tools.explain as module

    real = module._contribution

    def broken(*args):
        row = real(*args)
        return {**row, "contribution": row["contribution"] + 1}

    monkeypatch.setattr(module, "_contribution", broken)
    with pytest.raises(ReconciliationError):
        explain(olist_ro)
