"""Independent reference SQL for the evaluation, over the RAW Olist tables (orders, customers, order_items,
order_reviews). It must never import tools/ or agent/: it is the second, separate implementation each governed
metric is checked against, so a shared mistake is unlikely. A test enforces the import rule.

A spec is a dict: {"metric", "start", "end"} plus optional "customer_state" or "lateness" ("late" or "on_time").
"""

from __future__ import annotations

import sqlite3
from typing import Any

# One row per order, built from the raw tables only. The latest review per order, as the glossary defines it.
ORDERS = """
WITH o AS (
    SELECT o.order_id, c.customer_state AS state,
           CASE WHEN o.order_status = 'delivered' AND o.order_delivered_customer_date IS NOT NULL THEN 1 ELSE 0 END
               AS delivered,
           CASE WHEN o.order_status = 'delivered' AND o.order_delivered_customer_date IS NOT NULL
                THEN date(o.order_delivered_customer_date) > date(o.order_estimated_delivery_date) END AS late,
           CASE WHEN o.order_status IN ('canceled', 'unavailable') THEN 1 ELSE 0 END AS cancelled,
           julianday(o.order_delivered_customer_date) - julianday(o.order_purchase_timestamp) AS days,
           (SELECT r.review_score FROM order_reviews r WHERE r.order_id = o.order_id
            ORDER BY r.review_creation_date DESC, r.review_answer_timestamp DESC, r.review_id DESC LIMIT 1) AS score,
           (SELECT SUM(i.price) FROM order_items i WHERE i.order_id = o.order_id) AS price,
           (SELECT SUM(i.freight_value) FROM order_items i WHERE i.order_id = o.order_id) AS freight
    FROM orders o JOIN customers c ON c.customer_id = o.customer_id
    WHERE date(o.order_purchase_timestamp) BETWEEN '{start}' AND '{end}'
)
"""
EXPRESSIONS = {
    "late_delivery_rate": "100.0 * SUM(late) / SUM(delivered)",
    "avg_review_score": "AVG(score)",
    "low_review_rate": "100.0 * SUM(score <= 2) / COUNT(score)",
    "cancellation_rate": "100.0 * SUM(cancelled) / COUNT(*)",
    "order_count": "COUNT(*)",
    "avg_delivery_days": "AVG(CASE WHEN delivered = 1 THEN days END)",
    "gmv": "SUM(CASE WHEN delivered = 1 THEN price END)",
    "freight_share": "100.0 * SUM(CASE WHEN delivered = 1 THEN freight END) "
    "/ SUM(CASE WHEN delivered = 1 THEN price + freight END)",
}
SAFE_STATE = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ")


def _date(text: str) -> str:
    if len(text) != 10 or text[4] != "-" or text[7] != "-" or not text.replace("-", "").isdigit():
        raise ValueError(f"not an ISO date: {text}")
    return text


def _where(spec: dict[str, Any]) -> str:
    clauses = []
    state = spec.get("customer_state")
    if state:
        if len(state) != 2 or not set(state) <= SAFE_STATE:
            raise ValueError(f"not a state code: {state}")
        clauses.append(f"state = '{state}'")
    if spec.get("lateness") == "late":
        clauses.append("late = 1")
    elif spec.get("lateness") == "on_time":
        clauses.append("late = 0")
    return f" WHERE {' AND '.join(clauses)}" if clauses else ""


def reference_sql(spec: dict[str, Any]) -> str:
    """The reference query for one value. Specs come from eval/cases.py, never from user input."""
    head = ORDERS.format(start=_date(spec["start"]), end=_date(spec["end"]))
    return f"{head}SELECT {EXPRESSIONS[spec['metric']]} FROM o{_where(spec)}"


def top_group_sql(spec: dict[str, Any]) -> str:
    """The highest-rate group: by customer state, or by seller over raw order_items (each seller of an order)."""
    head = ORDERS.format(start=_date(spec["start"]), end=_date(spec["end"]))
    minimum = int(spec.get("min_delivered", 0))
    if spec["group"] == "seller":
        return (
            f"{head}, os AS (SELECT DISTINCT order_id, seller_id FROM order_items)\n"
            "SELECT os.seller_id, 100.0 * SUM(o.late) / SUM(o.delivered) AS value FROM os JOIN o ON o.order_id = "
            f"os.order_id GROUP BY os.seller_id HAVING SUM(o.delivered) >= {minimum} ORDER BY value DESC, os.seller_id "
            "LIMIT 1"
        )
    return (
        f"{head}SELECT state, 100.0 * SUM(late) / SUM(delivered) AS value FROM o GROUP BY state "
        f"HAVING SUM(delivered) >= {minimum} ORDER BY value DESC, state LIMIT 1"
    )


def reference_value(connection: sqlite3.Connection, sql: str) -> float:
    value = connection.execute(sql).fetchone()[0]
    if value is None:
        raise ValueError("The reference query returned no data.")
    return float(value)


def reference_top_group(connection: sqlite3.Connection, sql: str) -> tuple[str, float]:
    row = connection.execute(sql).fetchone()
    if row is None:
        raise ValueError("The reference query returned no group.")
    return str(row[0]), float(row[1])


def pct_change(before: float, after: float) -> float:
    return (after - before) / abs(before) * 100
