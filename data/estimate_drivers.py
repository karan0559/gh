"""
data/estimate_drivers.py – independent estimates of each planted driver's size.

Uses raw SQL only and imports nothing from tools/, so these figures can check the tools rather than
repeat them. They overlap and are not an additive bridge: see "Known limits" in README.md.

Usage:
    python -m data.estimate_drivers                  # print the estimates
    python -m data.estimate_drivers --write          # also update data/driver_estimates.json
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from data.config import (
    CHURNED_CUSTOMER,
    DEFECTIVE_PRODUCT,
    DEFECTIVE_REGION,
    STOCKOUT_END,
    STOCKOUT_PRODUCT,
    STOCKOUT_REGION,
    STOCKOUT_START,
)
from data.generate import DB_PATH

ESTIMATES_PATH = Path(__file__).parent / "driver_estimates.json"

NORTH = 1
Q2_2025 = ("2025-04-01", "2025-06-30")
Q2_2026 = ("2026-04-01", "2026-06-30")
Q3_2026 = ("2026-07-01", "2026-09-30")
Q3_DAYS = 92
CLEAN_ORDERS = """
    WITH clean AS (
        SELECT *
        FROM orders
        WHERE order_id IN (SELECT MIN(order_id) FROM orders WHERE status = 'completed' GROUP BY order_ref)
    ),
    refunds AS (SELECT order_id, SUM(refund_amount) AS refund FROM returns GROUP BY order_id)
"""


def _north_net(conn: sqlite3.Connection, period: tuple[str, str], customer_clause: str = "") -> float:
    sql = f"""{CLEAN_ORDERS}
    SELECT COALESCE(SUM(revenue - discount_amount - COALESCE(refund, 0)), 0)
    FROM clean LEFT JOIN refunds USING (order_id)
    WHERE region_id = ? AND order_date BETWEEN ? AND ? {customer_clause}
    """
    return conn.execute(sql, (NORTH, *period)).fetchone()[0]


def _stockout_lost_sales(conn: sqlite3.Connection) -> float:
    """Apply the product's sales rate on Q3 days outside the stockout to the stockout days."""
    stockout_days = (STOCKOUT_END - STOCKOUT_START).days + 1
    outside_sales = conn.execute(
        f"""{CLEAN_ORDERS}
        SELECT COALESCE(SUM(i.line_gross - i.line_discount), 0)
        FROM clean o JOIN order_items i USING (order_id)
        WHERE o.region_id = ? AND i.product_id = ?
          AND o.order_date BETWEEN ? AND ?
          AND o.order_date NOT BETWEEN ? AND ?
        """,
        (STOCKOUT_REGION, STOCKOUT_PRODUCT, *Q3_2026, STOCKOUT_START.isoformat(), STOCKOUT_END.isoformat()),
    ).fetchone()[0]
    return outside_sales / (Q3_DAYS - stockout_days) * stockout_days


def _defective_refunds(conn: sqlite3.Connection) -> float:
    return conn.execute(
        f"""{CLEAN_ORDERS}
        SELECT COALESCE(SUM(r.refund_amount), 0)
        FROM returns r JOIN clean o USING (order_id)
        WHERE r.reason = 'defective_batch' AND r.product_id = ? AND o.region_id = ?
        """,
        (DEFECTIVE_PRODUCT, DEFECTIVE_REGION),
    ).fetchone()[0]


def compute_estimates(conn: sqlite3.Connection) -> dict:
    """Estimate how much each driver lowers North's Q3 2026 net revenue, in INR."""
    q2, q3 = _north_net(conn, Q2_2026), _north_net(conn, Q3_2026)
    drop = q2 - q3
    without_churned = f"AND customer_id <> '{CHURNED_CUSTOMER}'"
    only_churned = f"AND customer_id = '{CHURNED_CUSTOMER}'"
    estimates = {
        "D1": (_stockout_lost_sales(conn), "Q3 sales rate outside the stockout, applied to the stockout days"),
        "D2": (
            _north_net(conn, Q2_2026, without_churned) - _north_net(conn, Q2_2025, without_churned),
            "Q2 2026 net revenue with the campaign minus Q2 2025, without the churned customer",
        ),
        "D3": (
            _north_net(conn, Q2_2026, only_churned) - _north_net(conn, Q3_2026, only_churned),
            "The churned customer's Q2 2026 net revenue minus its Q3 2026 net revenue",
        ),
        "D4": (_defective_refunds(conn), "Refunds with reason defective_batch on North orders"),
    }
    return {
        "north_q2_2026_net_revenue": round(q2, 2),
        "north_q3_2026_net_revenue": round(q3, 2),
        "north_drop": round(drop, 2),
        "drivers": {
            driver: {
                "estimate_inr": round(value, 2),
                "share_of_drop_pct": round(value / drop * 100, 2),
                "method": method,
            }
            for driver, (value, method) in estimates.items()
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Estimate planted driver sizes with raw SQL")
    parser.add_argument("--db", type=Path, default=DB_PATH, help="SQLite database to read")
    parser.add_argument("--write", action="store_true", help="Update data/driver_estimates.json")
    args = parser.parse_args()
    connection = sqlite3.connect(f"file:{args.db.as_posix()}?mode=ro", uri=True)
    result = compute_estimates(connection)
    connection.close()
    text = json.dumps(result, indent=2)
    print(text)
    if args.write:
        ESTIMATES_PATH.write_text(text + "\n", encoding="utf-8")
