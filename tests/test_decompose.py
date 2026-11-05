"""Tests for decompose_change, checked against the separate raw-SQL driver estimates."""

from __future__ import annotations

import ast
import json

import pytest
from pydantic import ValidationError

from data.config import CHURNED_CUSTOMER, DEFECTIVE_PRODUCT, STOCKOUT_PRODUCT
from data.estimate_drivers import ESTIMATES_PATH, compute_estimates
from tools.decompose import OTHER_GROUP, DecomposeRequest, decompose_change
from tools.errors import InvalidRequestError, ReconciliationError
from tools.metrics import MetricFilters, MetricRequest, Period, compute_metric

Q2_2026 = Period.quarter(2026, 2)
Q3_2026 = Period.quarter(2026, 3)
ALL_DIMENSIONS = ["region", "category", "product", "channel", "segment", "customer"]
NORTH = MetricFilters(region="North")


@pytest.fixture(scope="module")
def north(ro_conn):
    request = DecomposeRequest(period_a=Q2_2026, period_b=Q3_2026, filters=NORTH, dimensions=ALL_DIMENSIONS, top_n=50)
    return decompose_change(ro_conn, request)


def by_dimension(result, dimension):
    return next(item for item in result.decompositions if item.dimension == dimension)


def group_row(result, dimension, group):
    return next(row for row in by_dimension(result, dimension).contributions if row.group == group)


def test_total_matches_committed_truth(north, truth):
    assert north.total.value_a == truth["north_q2_2026_net_revenue"]
    assert north.total.value_b == truth["north_q3_2026_net_revenue"]


@pytest.mark.parametrize("dimension", ALL_DIMENSIONS)
def test_contributions_plus_residual_sum_to_the_total_change(north, dimension):
    item = by_dimension(north, dimension)
    assert sum(row.change for row in item.contributions) + item.residual == pytest.approx(north.total.change, abs=0.01)


@pytest.mark.parametrize("dimension", ALL_DIMENSIONS)
def test_residual_is_only_rounding(north, dimension):
    item = by_dimension(north, dimension)
    assert abs(item.residual) <= 0.005 * len(item.contributions) + 0.01


def test_bridge_effects_sum_to_the_change(north):
    total = north.total
    assert total.gross_effect + total.discount_effect + total.refund_effect == pytest.approx(total.change, abs=0.02)


@pytest.mark.parametrize("group", ["P-26", "P-16", "P-21"])
def test_each_contribution_bridge_sums_to_its_change(north, group):
    row = group_row(north, "product", group)
    assert row.gross_effect + row.discount_effect + row.refund_effect == pytest.approx(row.change, abs=0.02)


def test_unassigned_appears_as_a_region_contribution(ro_conn):
    request = DecomposeRequest(period_a=Q2_2026, period_b=Q3_2026, dimensions=["region"])
    regions = {row.group for row in decompose_change(ro_conn, request).decompositions[0].contributions}
    assert regions == {"North", "South", "East", "West", "unassigned"}


def test_top_n_groups_the_rest_and_still_reconciles(ro_conn):
    request = DecomposeRequest(period_a=Q2_2026, period_b=Q3_2026, filters=NORTH, dimensions=["customer"], top_n=3)
    result = decompose_change(ro_conn, request)
    item = result.decompositions[0]
    assert [row.group for row in item.contributions][-1] == OTHER_GROUP
    assert len(item.contributions) == 4
    assert item.other_group_count > 0
    assert sum(row.change for row in item.contributions) + item.residual == pytest.approx(result.total.change, abs=0.01)


def test_contributions_are_ranked_by_size(north):
    changes = [abs(row.change) for row in by_dimension(north, "product").contributions]
    assert changes == sorted(changes, reverse=True)


def test_churned_customer_matches_independent_estimate(north, db_conn):
    estimate = compute_estimates(db_conn)["drivers"]["D3"]["estimate_inr"]
    assert group_row(north, "customer", CHURNED_CUSTOMER).change == pytest.approx(-estimate, abs=0.01)


def test_churned_customer_is_the_largest_customer_change(north):
    assert by_dimension(north, "customer").contributions[0].group == CHURNED_CUSTOMER


def test_campaign_end_shows_in_the_bridge_as_a_discount_saving(north, db_conn):
    """With C-03 over, North has no Q3 discounts, so the discount effect is all of Q2's discounts."""
    q2_discounts = db_conn.execute(
        """
        SELECT SUM(discount_amount) FROM orders
        WHERE region_id = 1 AND status = 'completed' AND order_date BETWEEN '2026-04-01' AND '2026-06-30'
          AND order_id IN (SELECT MIN(order_id) FROM orders WHERE status = 'completed' GROUP BY order_ref)
        """
    ).fetchone()[0]
    assert north.total.discount_effect == pytest.approx(q2_discounts, abs=0.01)
    assert north.total.gross_effect < -north.total.discount_effect


def test_defective_product_shows_in_refund_effect(north, db_conn):
    estimate = compute_estimates(db_conn)["drivers"]["D4"]["estimate_inr"]
    row = group_row(north, "product", DEFECTIVE_PRODUCT)
    assert row.refund_effect < 0
    assert abs(row.refund_effect) >= 0.5 * estimate
    biggest_refund_fall = min(north_row.refund_effect for north_row in by_dimension(north, "product").contributions)
    assert row.refund_effect == biggest_refund_fall


def test_stockout_product_shows_a_large_gross_fall(north, db_conn):
    estimate = compute_estimates(db_conn)["drivers"]["D1"]["estimate_inr"]
    row = group_row(north, "product", STOCKOUT_PRODUCT)
    assert row.gross_effect < 0
    assert abs(row.gross_effect) >= estimate


def test_noise_can_outrank_a_planted_driver(north):
    """Documents a known limit: rank alone must not be read as cause (see README)."""
    top_product = by_dimension(north, "product").contributions[0].group
    assert top_product not in {STOCKOUT_PRODUCT, DEFECTIVE_PRODUCT}


def test_decompose_agrees_with_compute_metric(ro_conn, north):
    request = MetricRequest(metric="net_revenue", period=Q3_2026, filters=NORTH, group_by="channel")
    channels = {row.group: row.value for row in compute_metric(ro_conn, request).rows}
    assert group_row(north, "channel", "online").value_b == pytest.approx(channels["online"], abs=0.01)


def test_empty_periods_report_no_data(ro_conn):
    request = DecomposeRequest(
        period_a=Period(start="2030-01-01", end="2030-03-31"), period_b=Period(start="2030-04-01", end="2030-06-30")
    )
    result = decompose_change(ro_conn, request)
    assert result.no_data is True
    assert result.total.change == 0
    assert all(item.contributions == [] for item in result.decompositions)


def test_result_carries_evidence_and_query(north):
    assert north.evidence_id.startswith("decompose_change#")
    assert "clean_orders" in north.sql
    assert north.params_b == ["2026-07-01", "2026-09-30", "North"]


def test_failed_reconciliation_raises_instead_of_returning_numbers(ro_conn, monkeypatch):
    import tools.decompose as module

    real_fetch = module._fetch_components

    def lose_a_group(connection, period, filters, group_by):
        groups = real_fetch(connection, period, filters, group_by)
        if group_by is not None:
            groups.pop(next(iter(groups)))
        return groups

    monkeypatch.setattr(module, "_fetch_components", lose_a_group)
    with pytest.raises(ReconciliationError):
        decompose_change(ro_conn, DecomposeRequest(period_a=Q2_2026, period_b=Q3_2026, dimensions=["channel"]))


def test_identical_periods_and_bad_requests_are_rejected(ro_conn):
    with pytest.raises(InvalidRequestError):
        decompose_change(ro_conn, DecomposeRequest(period_a=Q2_2026, period_b=Q2_2026))
    with pytest.raises(ValidationError):
        DecomposeRequest(period_a=Q2_2026, period_b=Q3_2026, metric="return_rate")
    with pytest.raises(ValidationError):
        DecomposeRequest(period_a=Q2_2026, period_b=Q3_2026, dimensions=["email"])
    with pytest.raises(ValidationError):
        DecomposeRequest(period_a=Q2_2026, period_b=Q3_2026, dimensions=[])


def test_committed_driver_estimates_match_a_fresh_build(db_conn):
    committed = json.loads(ESTIMATES_PATH.read_text(encoding="utf-8"))
    assert committed == compute_estimates(db_conn)


def test_driver_estimates_do_not_import_the_tools():
    """Their value as a check depends on being independent of the code they check."""
    source = (ESTIMATES_PATH.parent / "estimate_drivers.py").read_text(encoding="utf-8")
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
        elif isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
    assert "tools" not in imported
