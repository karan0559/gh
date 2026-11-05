"""
tests/test_data_generation.py – tests for the data foundation.

Numeric expectations come from data/ground_truth.json (the single source of
truth). The db_conn and truth fixtures are defined in conftest.py and build a
fresh database in a temp directory — no pre-existing sales.db required.

The materiality section checks that planted drivers matter, not only that they
exist: an earlier dataset passed every existence check while its drivers were
too small, or pointed the wrong way (see docs/AUDIT.md).
"""

from __future__ import annotations

import datetime
import sqlite3
import subprocess
import sys

import pytest

from data.config import (
    CAMPAIGN_NORTH_ID,
    CHURNED_CUSTOMER,
    DEFAULT_SEED,
    DEFECTIVE_PRODUCT,
    DEFECTIVE_REGION,
    DEFECTIVE_RETURN_RATE,
    NUM_DUPLICATE_ORDERS,
    NUM_NULL_REGION_ORDERS,
    STOCKOUT_PRODUCT,
    STOCKOUT_REGION,
)
from tools.db import open_readonly_database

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
    """T13: The stockout product in North has the expected zero-stock weeks in Aug-Sep 2026."""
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


def test_d1_no_product_sales_during_stockout(db_conn):
    """D1: The stockout product has no North order-item rows during the stockout window."""
    n = scalar(
        db_conn,
        """
        SELECT COUNT(*)
        FROM order_items i
        JOIN orders o ON o.order_id = i.order_id
        WHERE i.product_id = ? AND o.region_id = ?
          AND o.order_date BETWEEN '2026-08-03' AND '2026-09-06'
        """,
        (STOCKOUT_PRODUCT, STOCKOUT_REGION),
    )
    assert n == 0


def test_d2_campaign_discount_ends_and_north_volume_drops(db_conn):
    """D2: C-03 discounts stop in Q3 and North order volume decreases."""
    campaign = db_conn.execute(
        "SELECT campaign_id, end_date, discount_pct FROM campaigns WHERE campaign_id = ?",
        (CAMPAIGN_NORTH_ID,),
    ).fetchone()
    assert campaign == (CAMPAIGN_NORTH_ID, "2026-06-30", 12.0)

    q2_discounted = scalar(
        db_conn,
        """
        SELECT COUNT(*)
        FROM order_items i
        JOIN orders o ON o.order_id = i.order_id
        WHERE o.region_id = 1 AND i.discount_pct = 12.0
          AND o.order_date BETWEEN '2026-04-01' AND '2026-06-30'
        """,
    )
    q3_discounted = scalar(
        db_conn,
        """
        SELECT COUNT(*)
        FROM order_items i
        JOIN orders o ON o.order_id = i.order_id
        WHERE o.region_id = 1 AND i.discount_pct = 12.0
          AND o.order_date BETWEEN '2026-07-01' AND '2026-09-30'
        """,
    )
    q2_orders = scalar(
        db_conn,
        "SELECT COUNT(*) FROM orders WHERE region_id = 1 AND order_date BETWEEN '2026-04-01' AND '2026-06-30'",
    )
    q3_orders = scalar(
        db_conn,
        "SELECT COUNT(*) FROM orders WHERE region_id = 1 AND order_date BETWEEN '2026-07-01' AND '2026-09-30'",
    )
    assert q2_discounted > 0
    assert q3_discounted == 0
    assert q3_orders < q2_orders * 0.98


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


def test_d3_churned_customer_orders_weekly_before_churn(db_conn):
    """D3: CU-B001 has one order on each Tuesday in Q2 before churn."""
    rows = db_conn.execute(
        """
        SELECT order_date
        FROM orders
        WHERE customer_id = ? AND order_date BETWEEN '2026-04-01' AND '2026-06-30'
        ORDER BY order_date
        """,
        (CHURNED_CUSTOMER,),
    ).fetchall()
    actual_dates = {datetime.date.fromisoformat(row[0]) for row in rows}
    expected_tuesdays = {
        day
        for day in (datetime.date(2026, 4, 1) + datetime.timedelta(days=offset) for offset in range(91))
        if day.weekday() == 1
    }
    assert expected_tuesdays <= actual_dates


def test_d4_defective_returns_present(db_conn, truth):
    """T15: At least the minimum defective_batch returns on the defective product in North Aug-Sep 2026."""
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


def test_d4_defective_return_rate(db_conn):
    """D4: The defective product's North return rate is close to the planted defective rate."""
    returned = scalar(
        db_conn,
        """
        SELECT COUNT(*)
        FROM returns r
        JOIN orders o ON o.order_id = r.order_id
        WHERE r.product_id = ? AND o.region_id = ? AND o.status = 'completed'
          AND o.order_date BETWEEN '2026-08-01' AND '2026-09-30'
        """,
        (DEFECTIVE_PRODUCT, DEFECTIVE_REGION),
    )
    eligible = scalar(
        db_conn,
        """
        SELECT COUNT(*)
        FROM order_items i
        JOIN orders o ON o.order_id = i.order_id
        WHERE i.product_id = ? AND o.region_id = ? AND o.status = 'completed'
          AND o.order_date BETWEEN '2026-08-01' AND '2026-09-30'
        """,
        (DEFECTIVE_PRODUCT, DEFECTIVE_REGION),
    )
    rate = returned / eligible
    assert abs(rate - DEFECTIVE_RETURN_RATE) <= 0.10, f"Return rate={rate:.3f}, expected≈{DEFECTIVE_RETURN_RATE:.3f}"


# ---------------------------------------------------------------------------
# 5b. Driver materiality (size and direction, by raw SQL)
# ---------------------------------------------------------------------------

Q2_2025 = ("2025-04-01", "2025-06-30")
Q3_2025 = ("2025-07-01", "2025-09-30")
Q2_2026 = ("2026-04-01", "2026-06-30")
Q3_2026 = ("2026-07-01", "2026-09-30")
CLEAN_ORDERS = """
    WITH clean AS (
        SELECT *
        FROM orders
        WHERE order_id IN (SELECT MIN(order_id) FROM orders WHERE status = 'completed' GROUP BY order_ref)
    ),
    refunds AS (SELECT order_id, SUM(refund_amount) AS refund FROM returns GROUP BY order_id)
"""


def _clean_net(conn: sqlite3.Connection, region_id: int, period: tuple[str, str], extra: str = "") -> float:
    """Net revenue with de-duplication before any region filter."""
    sql = f"""{CLEAN_ORDERS}
    SELECT COALESCE(SUM(revenue - discount_amount - COALESCE(refund, 0)), 0)
    FROM clean LEFT JOIN refunds USING (order_id)
    WHERE region_id = ? AND order_date BETWEEN ? AND ? {extra}
    """
    return conn.execute(sql, (region_id, *period)).fetchone()[0]


def _driver_effects(conn: sqlite3.Connection) -> dict[str, float]:
    """Estimate how much each planted driver lowers North net revenue, in INR."""
    # D1: sales rate on the Q3 days outside the stockout, applied to the 35 stockout days.
    outside_window = scalar(
        conn,
        f"""{CLEAN_ORDERS}
        SELECT SUM(i.line_gross - i.line_discount)
        FROM clean o JOIN order_items i USING (order_id)
        WHERE o.region_id = ? AND i.product_id = ?
          AND o.order_date BETWEEN '2026-07-01' AND '2026-09-30'
          AND o.order_date NOT BETWEEN '2026-08-03' AND '2026-09-06'
        """,
        (STOCKOUT_REGION, STOCKOUT_PRODUCT),
    )
    # D2: Q2 net revenue with the campaign against Q2 a year earlier, without the churned customer.
    without_churned = f"AND customer_id <> '{CHURNED_CUSTOMER}'"
    only_churned = f"AND customer_id = '{CHURNED_CUSTOMER}'"
    return {
        "D1": outside_window / 57 * 35,
        "D2": _clean_net(conn, 1, Q2_2026, without_churned) - _clean_net(conn, 1, Q2_2025, without_churned),
        "D3": _clean_net(conn, 1, Q2_2026, only_churned) - _clean_net(conn, 1, Q3_2026, only_churned),
        "D4": scalar(
            conn,
            f"""{CLEAN_ORDERS}
            SELECT SUM(r.refund_amount)
            FROM returns r JOIN clean o USING (order_id)
            WHERE r.reason = 'defective_batch' AND r.product_id = ? AND o.region_id = ?
            """,
            (DEFECTIVE_PRODUCT, DEFECTIVE_REGION),
        ),
    }


@pytest.mark.parametrize("driver", ["D1", "D2", "D3", "D4"])
def test_driver_is_at_least_five_percent_of_north_drop(db_conn, driver):
    """Each driver lowers North net revenue by at least 5% of the QoQ drop."""
    drop = _clean_net(db_conn, 1, Q2_2026) - _clean_net(db_conn, 1, Q3_2026)
    effect = _driver_effects(db_conn)[driver]
    assert effect >= 0.05 * drop, f"{driver}={effect:,.0f}, North drop={drop:,.0f}"


def test_d2_campaign_lifts_north_order_volume(db_conn):
    """D2: North orders in Q2 2026 are at least 15% above Q2 2025, with no such lift elsewhere."""
    sql = "SELECT COUNT(*) FROM orders WHERE region_id = ? AND order_date BETWEEN ? AND ?"
    north_lift = scalar(db_conn, sql, (1, *Q2_2026)) / scalar(db_conn, sql, (1, *Q2_2025))
    assert north_lift >= 1.15, f"North Q2 volume ratio={north_lift:.3f}"
    for peer in (2, 3, 4):
        peer_lift = scalar(db_conn, sql, (peer, *Q2_2026)) / scalar(db_conn, sql, (peer, *Q2_2025))
        assert peer_lift < 1.10, f"Region {peer} Q2 volume ratio={peer_lift:.3f}"


def test_north_year_on_year_decline_stands_out_from_peers(db_conn):
    """North's Q3 YoY decline is at least twice the largest peer's absolute YoY change."""

    def yoy_pct(region_id: int) -> float:
        before = _clean_net(db_conn, region_id, Q3_2025)
        return (_clean_net(db_conn, region_id, Q3_2026) - before) / before * 100

    north = yoy_pct(1)
    largest_peer = max(abs(yoy_pct(peer)) for peer in (2, 3, 4))
    assert north < 0
    assert abs(north) >= 2 * largest_peer, f"North YoY={north:.2f}%, largest peer={largest_peer:.2f}%"


def test_refund_never_exceeds_discounted_line_value(db_conn):
    """A refund is at most what the customer paid for that line."""
    overpaid = scalar(
        db_conn,
        """
        SELECT COUNT(*)
        FROM returns r
        WHERE r.refund_amount > (
            SELECT MAX(i.line_gross - i.line_discount)
            FROM order_items i
            WHERE i.order_id = r.order_id AND i.product_id = r.product_id
        ) + 0.01
        """,
    )
    assert overpaid == 0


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


def test_south_distractor_repeats_and_is_flat_year_over_year(db_conn):
    """South has a Q3 dip in both years and comparable Q3 net revenue."""
    q2_2025 = _net_revenue(db_conn, 2, "2025-04-01", "2025-06-30")
    q3_2025 = _net_revenue(db_conn, 2, "2025-07-01", "2025-09-30")
    q2_2026 = _net_revenue(db_conn, 2, "2026-04-01", "2026-06-30")
    q3_2026 = _net_revenue(db_conn, 2, "2026-07-01", "2026-09-30")
    assert q3_2025 < q2_2025
    assert q3_2026 < q2_2026
    assert within_pct(q3_2026, q3_2025, 10.0), f"South Q3 2026={q3_2026:,.0f}, 2025={q3_2025:,.0f}"


def test_foreign_key_integrity(db_conn):
    """All declared foreign-key relationships are valid."""
    assert db_conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_order_totals_match_order_items(db_conn):
    """Every order's gross and discount totals match its line items."""
    mismatches = db_conn.execute(
        """
        SELECT o.order_id
        FROM orders o
        LEFT JOIN (
            SELECT order_id, SUM(line_gross) AS gross, SUM(line_discount) AS discount
            FROM order_items
            GROUP BY order_id
        ) i ON i.order_id = o.order_id
        WHERE ABS(o.revenue - COALESCE(i.gross, 0.0)) > 0.01
           OR ABS(o.discount_amount - COALESCE(i.discount, 0.0)) > 0.01
        """
    ).fetchall()
    assert mismatches == []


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


def test_dataset_matches_committed_truth_exactly(db_conn, truth):
    """Seed 42 reproduces the committed figures exactly, including across Python versions in CI."""
    assert round(_clean_net(db_conn, 1, Q2_2026), 2) == truth["north_q2_2026_net_revenue"]
    assert round(_clean_net(db_conn, 1, Q3_2026), 2) == truth["north_q3_2026_net_revenue"]
    for table, expected in truth["counts"].items():
        assert scalar(db_conn, f"SELECT COUNT(*) FROM {table}") == expected, table


def test_readonly_open_creates_no_sidecar_files(tmp_path):
    """The generated database opens read-only without writing -wal or -shm files beside it."""
    from data.generate import generate

    db_path = tmp_path / "sales.db"
    generate(db_path=db_path, truth_path=tmp_path / "truth.json", seed=DEFAULT_SEED, scale=0.01)

    connection = open_readonly_database(db_path)
    try:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        assert connection.execute("SELECT COUNT(*) FROM regions").fetchone()[0] == 4
    finally:
        connection.close()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["sales.db", "truth.json"]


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
