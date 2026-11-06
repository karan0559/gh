"""Reference SQL for evaluation, written independently of ``tools/metrics.py`` and never importing ``tools/``.

The metric layer works line by line. This works at order level: net revenue is ``orders.revenue`` minus
``orders.discount_amount`` minus refunds, with duplicates removed through a correlated subquery rather than the
metric layer's ``IN (SELECT MIN(...))``. Two different routes to the same number make agreement meaningful.
"""

from __future__ import annotations

import sqlite3
from typing import Any

CLEAN = (
    "o.status = 'completed' AND o.order_id = (SELECT MIN(d.order_id) FROM orders d "
    "WHERE d.order_ref = o.order_ref AND d.status = 'completed')"
)
REFUNDS = "COALESCE((SELECT SUM(x.refund_amount) FROM returns x WHERE x.order_id = o.order_id), 0)"


def _filters(spec: dict[str, Any]) -> tuple[str, str]:
    """Joins and conditions. Values come from the committed case file, never from a model."""
    joins, where = [], [CLEAN, f"o.order_date BETWEEN '{spec['start']}' AND '{spec['end']}'"]
    if spec.get("region"):
        joins.append("JOIN regions g ON g.region_id = o.region_id")
        where.append(f"g.region_name = '{spec['region']}'")
    if spec.get("channel"):
        joins.append("JOIN channels c ON c.channel_id = o.channel_id")
        where.append(f"c.channel_name = '{spec['channel']}'")
    if spec.get("segment"):
        joins.append("JOIN customers s ON s.customer_id = o.customer_id")
        where.append(f"s.segment = '{spec['segment']}'")
    return " ".join(joins), " AND ".join(where)


def reference_sql(spec: dict[str, Any]) -> str:
    """One SELECT that returns one number for the metric described by ``spec``."""
    joins, where = _filters(spec)
    metric = spec["metric"]
    if spec.get("category"):
        # Category belongs to a product, so this metric is computed per order and product. Refunds are subtracted
        # once per order and product: 6,446 orders repeat a product across lines, and subtracting per line
        # double-counted refunds by ₹455,787.89 on North Electronics in Q3 2026 until this was fixed.
        assert metric == "net_revenue", "category references support net revenue only"
        return (
            "SELECT SUM(l.net - COALESCE((SELECT SUM(x.refund_amount) FROM returns x WHERE x.order_id = l.order_id "
            "AND x.product_id = l.product_id), 0)) FROM (SELECT i.order_id, i.product_id, "
            f"SUM(i.line_gross - i.line_discount) AS net FROM orders o {joins} "
            "JOIN order_items i ON i.order_id = o.order_id JOIN products p ON p.product_id = i.product_id "
            f"WHERE {where} AND p.category = '{spec['category']}' GROUP BY i.order_id, i.product_id) l"
        )
    if metric == "net_revenue":
        return f"SELECT SUM(o.revenue - o.discount_amount - {REFUNDS}) FROM orders o {joins} WHERE {where}"
    if metric == "gross_revenue":
        return f"SELECT SUM(o.revenue) FROM orders o {joins} WHERE {where}"
    if metric == "order_count":
        return f"SELECT COUNT(*) FROM orders o {joins} WHERE {where}"
    if metric == "aov":
        net = f"SUM(o.revenue - o.discount_amount - {REFUNDS})"
        return f"SELECT {net} * 1.0 / COUNT(*) FROM orders o {joins} WHERE {where}"
    if metric == "return_rate":
        return (
            "SELECT (SELECT COUNT(*) FROM returns x WHERE x.order_id IN (SELECT o.order_id FROM orders o "
            f"{joins} WHERE {where})) * 1.0 / (SELECT COUNT(*) FROM order_items i WHERE i.order_id IN "
            f"(SELECT o.order_id FROM orders o {joins} WHERE {where}))"
        )
    raise ValueError(f"no reference for {metric}")


def reference_value(connection: sqlite3.Connection, sql: str) -> float:
    value = connection.execute(sql).fetchone()[0]
    if value is None:
        raise ValueError(f"reference query returned no value: {sql[:80]}")
    return float(value)


def pct_change(before: float, after: float) -> float:
    return (after - before) / abs(before) * 100
