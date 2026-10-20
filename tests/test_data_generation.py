"""
tests/test_data_generation.py – 17 tests for the Milestone 1 data foundation.

All tests use the pre-built sales.db (seed 42, scale 1.0).
If the DB does not exist, the session-scoped fixture builds it once.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from data.config import (
    CHURNED_CUSTOMER,
    DEFAULT_SEED,
    DEFECTIVE_PRODUCT,
    DEFECTIVE_REGION,
    GT_COUNT_TOLERANCE,
    GT_DEFECTIVE_RETURNS_MIN,
    GT_NORTH_Q2_2026_NET_REVENUE,
    GT_NORTH_Q3_2026_NET_REVENUE,
    GT_NUM_CAMPAIGNS,
    GT_NUM_CUSTOMERS,
    GT_NUM_INVENTORY_ROWS,
    GT_NUM_ORDER_ITEMS,
    GT_NUM_ORDERS,
    GT_NUM_PRODUCTS,
    GT_NUM_REGIONS,
    GT_NUM_RETURNS,
    GT_STOCKOUT_ZERO_WEEKS,
    GT_TOLERANCE_PCT,
    NUM_NULL_REGION_ORDERS,
    STOCKOUT_PRODUCT,
    STOCKOUT_REGION,
)

DB_PATH = Path("data/sales.db")
TRUTH_PATH = Path("data/ground_truth.json")


# ---------------------------------------------------------------------------
# Session-scoped fixture: build DB once if missing
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def db_path(tmp_path_factory) -> Path:
    """Return path to sales.db, building it if needed."""
    if DB_PATH.exists():
        return DB_PATH
    # Build in default location
    from data.generate import generate

    generate()
    return DB_PATH


@pytest.fixture(scope="session")
def conn(db_path) -> sqlite3.Connection:
    c = sqlite3.connect(db_path)
    yield c
    c.close()


@pytest.fixture(scope="session")
def truth(db_path) -> dict:
    if TRUTH_PATH.exists():
        return json.loads(TRUTH_PATH.read_text())
    from data.generate import generate

    return generate()


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------


def scalar(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> float:
    row = conn.execute(sql, params).fetchone()
    return row[0] if row else 0


def within_pct(actual: float, expected: float, pct: float) -> bool:
    if expected == 0:
        return actual == 0
    return abs(actual - expected) / abs(expected) * 100 <= pct


# ---------------------------------------------------------------------------
# 1. Schema structure
# ---------------------------------------------------------------------------


def test_required_tables_exist(conn):
    """T01: All required tables exist."""
    required = [
        "regions",
        "channels",
        "customers",
        "products",
        "campaigns",
        "orders",
        "order_items",
        "returns",
        "inventory_weekly",
        "column_metadata",
    ]
    existing = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for t in required:
        assert t in existing, f"Table {t!r} is missing"


# ---------------------------------------------------------------------------
# 2. Reference data integrity
# ---------------------------------------------------------------------------


def test_region_count(conn):
    """T02: Exactly 4 regions."""
    assert scalar(conn, "SELECT COUNT(*) FROM regions") == GT_NUM_REGIONS


def test_campaign_count(conn):
    """T03: Exactly 4 campaigns."""
    assert scalar(conn, "SELECT COUNT(*) FROM campaigns") == GT_NUM_CAMPAIGNS


# ---------------------------------------------------------------------------
# 3. Dataset sizes (±GT_COUNT_TOLERANCE)
# ---------------------------------------------------------------------------


def test_order_count(conn):
    """T04: Order count within tolerance of expected."""
    n = scalar(conn, "SELECT COUNT(*) FROM orders")
    assert abs(n - GT_NUM_ORDERS) <= GT_COUNT_TOLERANCE, f"Orders={n}, expected≈{GT_NUM_ORDERS}"


def test_order_items_count(conn):
    """T05: Order-items count within tolerance."""
    n = scalar(conn, "SELECT COUNT(*) FROM order_items")
    assert abs(n - GT_NUM_ORDER_ITEMS) <= GT_COUNT_TOLERANCE, f"Items={n}, expected≈{GT_NUM_ORDER_ITEMS}"


def test_returns_count(conn):
    """T06: Returns count within tolerance."""
    n = scalar(conn, "SELECT COUNT(*) FROM returns")
    assert abs(n - GT_NUM_RETURNS) <= GT_COUNT_TOLERANCE, f"Returns={n}, expected≈{GT_NUM_RETURNS}"


def test_inventory_count(conn):
    """T07: Inventory row count within tolerance."""
    n = scalar(conn, "SELECT COUNT(*) FROM inventory_weekly")
    assert abs(n - GT_NUM_INVENTORY_ROWS) <= GT_COUNT_TOLERANCE, f"Inventory={n}, expected≈{GT_NUM_INVENTORY_ROWS}"


def test_customer_count(conn):
    """T08: Customer count within tolerance."""
    n = scalar(conn, "SELECT COUNT(*) FROM customers")
    assert abs(n - GT_NUM_CUSTOMERS) <= GT_COUNT_TOLERANCE, f"Customers={n}, expected≈{GT_NUM_CUSTOMERS}"


def test_product_count(conn):
    """T09: Exactly 30 products."""
    assert scalar(conn, "SELECT COUNT(*) FROM products") == GT_NUM_PRODUCTS


# ---------------------------------------------------------------------------
# 4. Headline revenue drop
# ---------------------------------------------------------------------------


def _net_revenue(conn: sqlite3.Connection, region_id: int, start: str, end: str) -> float:
    sql = """
    WITH deduped AS (
        SELECT MIN(order_id) AS order_id
        FROM orders
        WHERE order_date BETWEEN ? AND ?
          AND status = 'completed'
          AND region_id = ?
        GROUP BY order_ref
    ),
    base AS (
        SELECT o.order_id, o.revenue, o.discount_amount
        FROM orders o JOIN deduped d ON o.order_id = d.order_id
    ),
    refunds AS (
        SELECT r.order_id, SUM(r.refund_amount) AS total_refund
        FROM returns r JOIN deduped d ON r.order_id = d.order_id
        GROUP BY r.order_id
    )
    SELECT SUM(b.revenue - b.discount_amount - COALESCE(refunds.total_refund, 0))
    FROM base b
    LEFT JOIN refunds ON b.order_id = refunds.order_id
    """
    row = conn.execute(sql, (start, end, region_id)).fetchone()
    return row[0] or 0.0


def test_north_q2_2026_net_revenue(conn):
    """T10: North Q2 2026 net revenue within 1% of expected."""
    actual = _net_revenue(conn, 1, "2026-04-01", "2026-06-30")
    assert within_pct(actual, GT_NORTH_Q2_2026_NET_REVENUE, GT_TOLERANCE_PCT), (
        f"North Q2 net revenue={actual:,.0f}, expected≈{GT_NORTH_Q2_2026_NET_REVENUE:,.0f}"
    )


def test_north_q3_2026_net_revenue(conn):
    """T11: North Q3 2026 net revenue within 1% of expected."""
    actual = _net_revenue(conn, 1, "2026-07-01", "2026-09-30")
    assert within_pct(actual, GT_NORTH_Q3_2026_NET_REVENUE, GT_TOLERANCE_PCT), (
        f"North Q3 net revenue={actual:,.0f}, expected≈{GT_NORTH_Q3_2026_NET_REVENUE:,.0f}"
    )


def test_north_drop_is_negative_and_significant(conn):
    """T12: North net revenue dropped by at least 4% QoQ."""
    q2 = _net_revenue(conn, 1, "2026-04-01", "2026-06-30")
    q3 = _net_revenue(conn, 1, "2026-07-01", "2026-09-30")
    drop_pct = (q3 - q2) / q2 * 100
    assert drop_pct < -4.0, f"Expected drop < -4%, got {drop_pct:.2f}%"


# ---------------------------------------------------------------------------
# 5. Planted drivers
# ---------------------------------------------------------------------------


def test_d1_stockout_zero_weeks(conn):
    """T13: P-17 North has at least GT_STOCKOUT_ZERO_WEEKS zero-stock weeks in Aug-Sep 2026."""
    n = scalar(
        conn,
        """
        SELECT COUNT(*) FROM inventory_weekly
        WHERE product_id = ? AND region_id = ? AND stock_on_hand = 0
          AND week_start BETWEEN '2026-08-03' AND '2026-09-06'
        """,
        (STOCKOUT_PRODUCT, STOCKOUT_REGION),
    )
    assert n >= GT_STOCKOUT_ZERO_WEEKS, f"Zero-stock weeks={n}, expected>={GT_STOCKOUT_ZERO_WEEKS}"


def test_d3_churned_customer_no_q3_orders(conn):
    """T14: CU-B001 has zero orders in North Q3 2026."""
    n = scalar(
        conn,
        """
        SELECT COUNT(*) FROM orders
        WHERE customer_id = ? AND order_date BETWEEN '2026-07-01' AND '2026-09-30'
        """,
        (CHURNED_CUSTOMER,),
    )
    assert n == 0, f"Churned customer has {n} orders in Q3 2026"


def test_d4_defective_returns_present(conn):
    """T15: At least GT_DEFECTIVE_RETURNS_MIN defective_batch returns on P-22 in North Aug-Sep 2026."""
    n = scalar(
        conn,
        """
        SELECT COUNT(*) FROM returns r
        JOIN orders o ON r.order_id = o.order_id
        WHERE r.product_id = ? AND o.region_id = ?
          AND r.return_date BETWEEN '2026-08-01' AND '2026-09-30'
          AND r.reason = 'defective_batch'
        """,
        (DEFECTIVE_PRODUCT, DEFECTIVE_REGION),
    )
    assert n >= GT_DEFECTIVE_RETURNS_MIN, f"Defective returns={n}, expected>={GT_DEFECTIVE_RETURNS_MIN}"


# ---------------------------------------------------------------------------
# 6. South distractor
# ---------------------------------------------------------------------------


def test_south_distractor_q3_dip(conn):
    """T16: South net revenue in Q3 2026 is lower than Q2 2026 (seasonal dip, not driver)."""

    def south_net(start: str, end: str) -> float:
        sql = """
        WITH deduped AS (
            SELECT MIN(order_id) AS order_id
            FROM orders
            WHERE order_date BETWEEN ? AND ?
              AND status = 'completed'
              AND region_id = 2
            GROUP BY order_ref
        ),
        base AS (
            SELECT o.order_id, o.revenue, o.discount_amount
            FROM orders o JOIN deduped d ON o.order_id = d.order_id
        ),
        refunds AS (
            SELECT r.order_id, SUM(r.refund_amount) AS total_refund
            FROM returns r JOIN deduped d ON r.order_id = d.order_id
            GROUP BY r.order_id
        )
        SELECT SUM(b.revenue - b.discount_amount - COALESCE(refunds.total_refund, 0))
        FROM base b
        LEFT JOIN refunds ON b.order_id = refunds.order_id
        """
        row = conn.execute(sql, (start, end)).fetchone()
        return row[0] or 0.0

    q2 = south_net("2026-04-01", "2026-06-30")
    q3 = south_net("2026-07-01", "2026-09-30")
    assert q3 < q2, f"South Q3={q3:,.0f} not < South Q2={q2:,.0f}"


# ---------------------------------------------------------------------------
# 7. Edge cases
# ---------------------------------------------------------------------------


def test_edge_duplicate_orders(conn):
    """T17a (part of T17): Duplicate order_refs exist."""
    rows = conn.execute(
        "SELECT COUNT(*) FROM (SELECT order_ref FROM orders GROUP BY order_ref HAVING COUNT(*) > 1)"
    ).fetchone()[0]
    assert rows >= 1, "No duplicate order_refs found"


def test_edge_null_region_orders(conn):
    """T17b: Some orders have NULL region_id."""
    n = scalar(conn, "SELECT COUNT(*) FROM orders WHERE region_id IS NULL")
    assert n >= NUM_NULL_REGION_ORDERS // 2, f"NULL-region orders={n}"


def test_edge_injection_notes(conn):
    """T17c: Some orders have injection text in notes."""
    n = scalar(conn, "SELECT COUNT(*) FROM orders WHERE notes IS NOT NULL AND notes != ''")
    assert n >= 1, "No injection notes found"


# ---------------------------------------------------------------------------
# 8. Determinism
# ---------------------------------------------------------------------------


def test_determinism_same_seed(tmp_path):
    """T18: Re-running generate() with same seed produces identical row counts."""
    from data.generate import generate

    p1 = tmp_path / "a.db"
    p2 = tmp_path / "b.db"
    t1 = tmp_path / "a.json"
    t2 = tmp_path / "b.json"

    generate(db_path=p1, truth_path=t1, seed=DEFAULT_SEED, scale=0.1)
    generate(db_path=p2, truth_path=t2, seed=DEFAULT_SEED, scale=0.1)

    c1 = sqlite3.connect(p1)
    c2 = sqlite3.connect(p2)

    for table in ["orders", "order_items", "returns", "inventory_weekly", "customers"]:
        n1 = c1.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        n2 = c2.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        assert n1 == n2, f"Table {table}: run1={n1}, run2={n2} differ"

    # Also check net revenue for determinism
    t1_data = json.loads(t1.read_text())
    t2_data = json.loads(t2.read_text())
    assert t1_data["north_q2_2026_net_revenue"] == t2_data["north_q2_2026_net_revenue"]
    c1.close()
    c2.close()
