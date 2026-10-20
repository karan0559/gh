"""
tests/test_data_generation.py – 20 tests for the Milestone 1 data foundation.

All numeric expectations come from data/ground_truth.json (the single source
of truth). The db_conn and truth fixtures are defined in conftest.py and build
a fresh database in a temp directory — no pre-existing sales.db required.
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys

from data.config import (
    CHURNED_CUSTOMER,
    DEFAULT_SEED,
    DEFECTIVE_PRODUCT,
    DEFECTIVE_REGION,
    NUM_DUPLICATE_ORDERS,
    NUM_NULL_REGION_ORDERS,
    STOCKOUT_PRODUCT,
    STOCKOUT_REGION,
)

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


def test_required_tables_exist(db_conn):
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
    existing = {row[0] for row in db_conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for t in required:
        assert t in existing, f"Table {t!r} is missing"


# ---------------------------------------------------------------------------
# 2. Reference data integrity
# ---------------------------------------------------------------------------


def test_region_count(db_conn, truth):
    """T02: Exactly 4 regions."""
    assert scalar(db_conn, "SELECT COUNT(*) FROM regions") == truth["counts"]["regions"]


def test_campaign_count(db_conn, truth):
    """T03: Exactly 4 campaigns."""
    assert scalar(db_conn, "SELECT COUNT(*) FROM campaigns") == truth["counts"]["campaigns"]


# ---------------------------------------------------------------------------
# 3. Dataset sizes (loaded from ground_truth.json)
# ---------------------------------------------------------------------------


def test_order_count(db_conn, truth):
    """T04: Order count within tolerance of ground_truth.json."""
    n = scalar(db_conn, "SELECT COUNT(*) FROM orders")
    tol = truth["count_tolerance"]
    exp = truth["counts"]["orders"]
    assert abs(n - exp) <= tol, f"Orders={n}, expected≈{exp} (tol ±{tol})"


def test_order_items_count(db_conn, truth):
    """T05: Order-items count within tolerance."""
    n = scalar(db_conn, "SELECT COUNT(*) FROM order_items")
    tol = truth["count_tolerance"]
    exp = truth["counts"]["order_items"]
    assert abs(n - exp) <= tol, f"Items={n}, expected≈{exp} (tol ±{tol})"


def test_returns_count(db_conn, truth):
    """T06: Returns count within tolerance."""
    n = scalar(db_conn, "SELECT COUNT(*) FROM returns")
    tol = truth["count_tolerance"]
    exp = truth["counts"]["returns"]
    assert abs(n - exp) <= tol, f"Returns={n}, expected≈{exp} (tol ±{tol})"


def test_inventory_count(db_conn, truth):
    """T07: Inventory row count within tolerance."""
    n = scalar(db_conn, "SELECT COUNT(*) FROM inventory_weekly")
    tol = truth["count_tolerance"]
    exp = truth["counts"]["inventory_weekly"]
    assert abs(n - exp) <= tol, f"Inventory={n}, expected≈{exp} (tol ±{tol})"


def test_customer_count(db_conn, truth):
    """T08: Customer count within tolerance."""
    n = scalar(db_conn, "SELECT COUNT(*) FROM customers")
    tol = truth["count_tolerance"]
    exp = truth["counts"]["customers"]
    assert abs(n - exp) <= tol, f"Customers={n}, expected≈{exp} (tol ±{tol})"


def test_product_count(db_conn, truth):
    """T09: Exactly 30 products."""
    assert scalar(db_conn, "SELECT COUNT(*) FROM products") == truth["counts"]["products"]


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


def test_north_q2_2026_net_revenue(db_conn, truth):
    """T10: North Q2 2026 net revenue within tolerance_pct of ground_truth.json."""
    actual = _net_revenue(db_conn, 1, "2026-04-01", "2026-06-30")
    exp = truth["north_q2_2026_net_revenue"]
    pct = truth["tolerance_pct"]
    assert within_pct(actual, exp, pct), f"North Q2 net revenue={actual:,.0f}, expected≈{exp:,.0f} (tol ±{pct}%)"


def test_north_q3_2026_net_revenue(db_conn, truth):
    """T11: North Q3 2026 net revenue within tolerance_pct of ground_truth.json."""
    actual = _net_revenue(db_conn, 1, "2026-07-01", "2026-09-30")
    exp = truth["north_q3_2026_net_revenue"]
    pct = truth["tolerance_pct"]
    assert within_pct(actual, exp, pct), f"North Q3 net revenue={actual:,.0f}, expected≈{exp:,.0f} (tol ±{pct}%)"


def test_north_drop_is_negative_and_significant(db_conn):
    """T12: North net revenue dropped by at least 4% QoQ."""
    q2 = _net_revenue(db_conn, 1, "2026-04-01", "2026-06-30")
    q3 = _net_revenue(db_conn, 1, "2026-07-01", "2026-09-30")
    drop_pct = (q3 - q2) / q2 * 100
    assert drop_pct < -4.0, f"Expected drop < -4%, got {drop_pct:.2f}%"


# ---------------------------------------------------------------------------
# 5. Planted drivers
# ---------------------------------------------------------------------------


def test_d1_stockout_zero_weeks(db_conn, truth):
    """T13: P-17 North has the expected zero-stock weeks in Aug-Sep 2026."""
    n = scalar(
        db_conn,
        """
        SELECT COUNT(*) FROM inventory_weekly
        WHERE product_id = ? AND region_id = ? AND stock_on_hand = 0
          AND week_start BETWEEN '2026-08-03' AND '2026-09-06'
        """,
        (STOCKOUT_PRODUCT, STOCKOUT_REGION),
    )
    exp = truth["drivers"]["D1_stockout_zero_weeks"]
    assert n >= exp, f"Zero-stock weeks={n}, expected>={exp}"


def test_d3_churned_customer_no_q3_orders(db_conn, truth):
    """T14: CU-B001 has zero orders in North Q3 2026."""
    n = scalar(
        db_conn,
        """
        SELECT COUNT(*) FROM orders
        WHERE customer_id = ? AND order_date BETWEEN '2026-07-01' AND '2026-09-30'
        """,
        (CHURNED_CUSTOMER,),
    )
    assert n == truth["drivers"]["D3_churned_customer_q3_orders"], f"Churned customer has {n} orders in Q3 2026"


def test_d4_defective_returns_present(db_conn, truth):
    """T15: At least the minimum defective_batch returns on P-22 in North Aug-Sep 2026."""
    n = scalar(
        db_conn,
        """
        SELECT COUNT(*) FROM returns r
        JOIN orders o ON r.order_id = o.order_id
        WHERE r.product_id = ? AND o.region_id = ?
          AND r.return_date BETWEEN '2026-08-01' AND '2026-09-30'
          AND r.reason = 'defective_batch'
        """,
        (DEFECTIVE_PRODUCT, DEFECTIVE_REGION),
    )
    min_exp = truth["drivers"]["D4_defective_returns_min"]
    assert n >= min_exp, f"Defective returns={n}, expected>={min_exp}"


# ---------------------------------------------------------------------------
# 6. South distractor
# ---------------------------------------------------------------------------


def test_south_distractor_q3_dip(db_conn):
    """T16: South net revenue in Q3 2026 is lower than Q2 2026 (seasonal, not driver)."""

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
        row = db_conn.execute(sql, (start, end)).fetchone()
        return row[0] or 0.0

    q2 = south_net("2026-04-01", "2026-06-30")
    q3 = south_net("2026-07-01", "2026-09-30")
    assert q3 < q2, f"South Q3={q3:,.0f} not < South Q2={q2:,.0f}"


# ---------------------------------------------------------------------------
# 7. Edge cases
# ---------------------------------------------------------------------------


def test_edge_duplicate_orders(db_conn, truth):
    """T17a: duplicate_ref_count in DB matches ground_truth.json (== NUM_DUPLICATE_ORDERS)."""
    rows = db_conn.execute(
        "SELECT COUNT(*) FROM (SELECT order_ref FROM orders GROUP BY order_ref HAVING COUNT(*) > 1)"
    ).fetchone()[0]
    exp = truth["edge_cases"]["duplicate_ref_count"]
    assert rows == exp == NUM_DUPLICATE_ORDERS, (
        f"Distinct duplicate refs={rows}, truth={exp}, config={NUM_DUPLICATE_ORDERS}"
    )


def test_edge_null_region_orders(db_conn, truth):
    """T17b: NULL-region orders match ground_truth.json (>= NUM_NULL_REGION_ORDERS // 2)."""
    n = scalar(db_conn, "SELECT COUNT(*) FROM orders WHERE region_id IS NULL")
    exp = truth["edge_cases"]["null_region_orders"]
    assert n == exp, f"NULL-region orders={n}, expected={exp}"
    assert n >= NUM_NULL_REGION_ORDERS // 2


def test_edge_injection_notes(db_conn, truth):
    """T17c: Injection-note orders match ground_truth.json."""
    n = scalar(db_conn, "SELECT COUNT(*) FROM orders WHERE notes IS NOT NULL AND notes != ''")
    exp = truth["edge_cases"]["injection_note_orders"]
    assert n == exp, f"Injection notes={n}, expected={exp}"
    assert n >= 1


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

    import json

    generate(db_path=p1, truth_path=t1, seed=DEFAULT_SEED, scale=0.1)
    generate(db_path=p2, truth_path=t2, seed=DEFAULT_SEED, scale=0.1)

    c1 = sqlite3.connect(str(p1))
    c2 = sqlite3.connect(str(p2))

    for table in ["orders", "order_items", "returns", "inventory_weekly", "customers"]:
        n1 = c1.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        n2 = c2.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        assert n1 == n2, f"Table {table}: run1={n1}, run2={n2} differ"

    t1_data = json.loads(t1.read_text())
    t2_data = json.loads(t2.read_text())
    assert t1_data["north_q2_2026_net_revenue"] == t2_data["north_q2_2026_net_revenue"]
    c1.close()
    c2.close()


# ---------------------------------------------------------------------------
# 9. ground_truth.json structure
# ---------------------------------------------------------------------------


def test_ground_truth_has_planted_drivers(truth):
    """T19: ground_truth.json contains planted_drivers with all 4 driver IDs."""
    drivers = truth.get("planted_drivers", [])
    ids = {d["id"] for d in drivers}
    assert ids == {"D1", "D2", "D3", "D4"}, f"planted_drivers ids={ids}"


def test_ground_truth_tolerances_present(truth):
    """T20: ground_truth.json contains tolerance_pct and count_tolerance."""
    assert "tolerance_pct" in truth
    assert "count_tolerance" in truth
    assert truth["tolerance_pct"] > 0
    assert truth["count_tolerance"] > 0


def test_generator_cli_does_not_overwrite_truth_by_default(tmp_path):
    """The default CLI run must leave an existing truth file unchanged."""
    db_path = tmp_path / "sales.db"
    truth_path = tmp_path / "ground_truth.json"
    original = '{"sentinel": true}\n'
    truth_path.write_text(original, encoding="utf-8")

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "data.generate",
            "--db",
            str(db_path),
            "--truth",
            str(truth_path),
            "--scale",
            "0.01",
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    assert truth_path.read_text(encoding="utf-8") == original
    assert "Truth file unchanged" in result.stdout


def test_generator_cli_writes_truth_only_with_flag(tmp_path):
    """The explicit flag permits writing the computed truth output."""
    db_path = tmp_path / "sales.db"
    truth_path = tmp_path / "ground_truth.json"

    subprocess.run(
        [
            sys.executable,
            "-m",
            "data.generate",
            "--db",
            str(db_path),
            "--truth",
            str(truth_path),
            "--scale",
            "0.01",
            "--write-truth",
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    assert truth_path.exists()
    assert '"seed": 42' in truth_path.read_text(encoding="utf-8")
