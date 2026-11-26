"""Derived tables for the Olist database: one row per order, and one per order and seller.

Every order is kept. Data problems become flag columns, never deletions; docs/DATA_DECISIONS.md explains each.
Called by scripts/load_real_data.py after the raw load. Standard library only.
"""

from __future__ import annotations

import math
import sqlite3

EARTH_RADIUS_KM = 6371.0
# Brazil's bounding box, a little padded. Geolocation rows outside it are left out of the zip centroids (D7).
BRAZIL_LAT = (-33.8, 5.3)
BRAZIL_LNG = (-73.99, -34.7)
# Months with near-complete data. Outside them, monthly counts are tiny (D9), so rates are flagged, not used.
WINDOW_FIRST_MONTH = "2017-01"
WINDOW_LAST_MONTH = "2018-08"
# More than one centavo apart: 273 orders differ by exactly one centavo, which looks like rounding, not a data
# problem; a bare 0.01 cut-off also flips on floating-point noise in the sums (D10).
PAYMENT_TOLERANCE = 0.015


def haversine_km(lat1: float | None, lng1: float | None, lat2: float | None, lng2: float | None) -> float | None:
    """Great-circle distance in km, or None when a coordinate is missing."""
    if None in (lat1, lng1, lat2, lng2):
        return None
    phi1, phi2 = math.radians(lat1), math.radians(lat2)  # type: ignore[arg-type]
    d_phi = phi2 - phi1
    d_lambda = math.radians(lng2 - lng1)  # type: ignore[operator]
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


ZIP_CENTROIDS = """
CREATE TABLE zip_centroids AS
SELECT geolocation_zip_code_prefix AS zip_prefix, AVG(geolocation_lat) AS lat, AVG(geolocation_lng) AS lng,
       COUNT(*) AS source_rows
FROM geolocation
WHERE geolocation_lat BETWEEN ? AND ? AND geolocation_lng BETWEEN ? AND ?
GROUP BY geolocation_zip_code_prefix
"""

# One review per order: the most recent one (D4).
LATEST_REVIEWS = """
CREATE TABLE order_review_latest AS
SELECT order_id, review_id, review_score, review_creation_date, review_count
FROM (
    SELECT order_id, review_id, review_score, review_creation_date,
           COUNT(*) OVER (PARTITION BY order_id) AS review_count,
           ROW_NUMBER() OVER (PARTITION BY order_id
                              ORDER BY review_creation_date DESC, review_answer_timestamp DESC, review_id DESC) AS rn
    FROM order_reviews
)
WHERE rn = 1
"""

ORDER_FACTS = f"""
CREATE TABLE order_facts AS
WITH items AS (
    SELECT order_id, COUNT(*) AS item_count, COUNT(DISTINCT seller_id) AS seller_count,
           SUM(price) AS items_price, SUM(freight_value) AS freight_value, MIN(seller_id) AS first_seller_id
    FROM order_items GROUP BY order_id
),
payments AS (SELECT order_id, SUM(payment_value) AS payment_value FROM order_payments GROUP BY order_id)
SELECT
    o.order_id, o.customer_id, c.customer_unique_id, c.customer_state,
    c.customer_zip_code_prefix AS customer_zip_prefix,
    o.order_status,
    o.order_purchase_timestamp AS purchase_ts,
    date(o.order_purchase_timestamp) AS purchase_date,
    substr(o.order_purchase_timestamp, 1, 7) AS purchase_month,
    o.order_approved_at AS approved_ts,
    o.order_delivered_carrier_date AS carrier_ts,
    o.order_delivered_customer_date AS delivered_ts,
    date(o.order_estimated_delivery_date) AS estimated_date,
    CASE WHEN o.order_status = 'delivered' AND o.order_delivered_customer_date IS NOT NULL THEN 1 ELSE 0 END
        AS is_delivered,
    CASE WHEN o.order_status IN ('canceled', 'unavailable') THEN 1 ELSE 0 END AS is_cancelled,
    CASE WHEN o.order_status = 'delivered' AND o.order_delivered_customer_date IS NOT NULL
         THEN date(o.order_delivered_customer_date) > date(o.order_estimated_delivery_date) END AS is_late,
    CASE WHEN o.order_status = 'delivered' AND o.order_delivered_customer_date IS NOT NULL
         THEN CAST(julianday(date(o.order_delivered_customer_date))
                   - julianday(date(o.order_estimated_delivery_date)) AS INTEGER) END AS days_late,
    CASE WHEN o.order_status = 'delivered' AND o.order_delivered_customer_date IS NOT NULL
         THEN julianday(o.order_delivered_customer_date) - julianday(o.order_purchase_timestamp) END AS delivery_days,
    COALESCE(it.item_count, 0) AS item_count,
    COALESCE(it.seller_count, 0) AS seller_count,
    CASE WHEN it.seller_count = 1 THEN it.first_seller_id END AS single_seller_id,
    it.items_price, it.freight_value,
    it.freight_value / NULLIF(it.items_price + it.freight_value, 0) AS freight_share,
    p.payment_value,
    r.review_score, COALESCE(r.review_count, 0) AS review_count,
    CASE WHEN r.review_creation_date IS NOT NULL AND o.order_delivered_customer_date IS NOT NULL
         THEN date(r.review_creation_date) < date(o.order_delivered_customer_date) END AS review_before_delivery,
    NULL AS distance_km,
    CASE WHEN it.order_id IS NULL THEN 1 ELSE 0 END AS flag_no_items,
    CASE WHEN o.order_delivered_carrier_date < o.order_purchase_timestamp
           OR o.order_delivered_carrier_date < o.order_approved_at
           OR o.order_delivered_customer_date < o.order_delivered_carrier_date THEN 1 ELSE 0 END
        AS flag_timestamp_order,
    CASE WHEN (o.order_status = 'delivered' AND o.order_delivered_customer_date IS NULL)
           OR (o.order_status <> 'delivered' AND o.order_delivered_customer_date IS NOT NULL) THEN 1 ELSE 0 END
        AS flag_status_date,
    CASE WHEN p.payment_value IS NOT NULL AND it.order_id IS NOT NULL
          AND ABS(p.payment_value - (it.items_price + it.freight_value)) > {PAYMENT_TOLERANCE} THEN 1 ELSE 0 END
        AS flag_payment_mismatch,
    CASE WHEN substr(o.order_purchase_timestamp, 1, 7) BETWEEN ? AND ?
         THEN 0 ELSE 1 END AS flag_outside_window
FROM orders o
LEFT JOIN customers c ON c.customer_id = o.customer_id
LEFT JOIN items it ON it.order_id = o.order_id
LEFT JOIN payments p ON p.order_id = o.order_id
LEFT JOIN order_review_latest r ON r.order_id = o.order_id
"""

ORDER_DISTANCE = """
UPDATE order_facts SET distance_km = (
    SELECT haversine_km(cz.lat, cz.lng, sz.lat, sz.lng)
    FROM sellers s
    JOIN zip_centroids sz ON sz.zip_prefix = s.seller_zip_code_prefix
    JOIN zip_centroids cz ON cz.zip_prefix = order_facts.customer_zip_prefix
    WHERE s.seller_id = order_facts.single_seller_id
)
WHERE single_seller_id IS NOT NULL
"""

# One row per order and seller, carrying the order's outcome, so seller questions need no join (D14: an order with
# two sellers counts for both). Built after order_facts, which it copies the outcome columns from.
ORDER_SELLER_FACTS = """
CREATE TABLE order_seller_facts AS
WITH per_seller AS (
    SELECT order_id, seller_id, COUNT(*) AS item_count, SUM(price) AS items_price,
           SUM(freight_value) AS freight_value, MAX(shipping_limit_date) AS shipping_limit_date
    FROM order_items GROUP BY order_id, seller_id
)
SELECT p.order_id, p.seller_id, s.seller_state, s.seller_zip_code_prefix AS seller_zip_prefix,
       p.item_count, p.items_price, p.freight_value, p.shipping_limit_date,
       f.customer_state, f.order_status, f.purchase_date, f.purchase_month, f.carrier_ts, f.delivered_ts,
       f.estimated_date, f.is_delivered, f.is_cancelled, f.is_late, f.days_late, f.delivery_days, f.review_score,
       f.seller_count, f.flag_outside_window, f.flag_timestamp_order,
       haversine_km(cz.lat, cz.lng, sz.lat, sz.lng) AS distance_km
FROM per_seller p
JOIN sellers s ON s.seller_id = p.seller_id
JOIN order_facts f ON f.order_id = p.order_id
LEFT JOIN zip_centroids cz ON cz.zip_prefix = f.customer_zip_prefix
LEFT JOIN zip_centroids sz ON sz.zip_prefix = s.seller_zip_code_prefix
"""

# Only ID lookups are indexed. At about 100k rows a plain scan answers the tools' aggregates in 50 to 300 ms, while
# a date index made a whole-window query take 1.7 s (measured 21 Nov, D16): SQLite used it for ranges matching
# nearly every row.
INDEXES = (
    "CREATE UNIQUE INDEX ix_zip_centroids ON zip_centroids(zip_prefix)",
    "CREATE UNIQUE INDEX ix_order_review_latest ON order_review_latest(order_id)",
    "CREATE UNIQUE INDEX ix_order_facts ON order_facts(order_id)",
    "CREATE INDEX ix_order_seller_facts_order ON order_seller_facts(order_id)",
)

# What a query may read. get_schema and the SQL guard enforce this table; anything not listed is unreadable.
# is_pii = 1 blocks a column. Review text is listed but blocked separately as free text (tools/schema.py).
READABLE_TABLES = (
    "order_facts",
    "order_seller_facts",
    "order_review_latest",
    "orders",
    "order_items",
    "order_payments",
    "order_reviews",
    "customers",
    "sellers",
    "products",
    "category_translation",
)
PII_COLUMNS = frozenset(
    {
        ("order_facts", "customer_unique_id"),
        ("order_facts", "customer_zip_prefix"),
        ("customers", "customer_unique_id"),
        ("customers", "customer_zip_code_prefix"),
        ("customers", "customer_city"),
    }
)

GEOLOCATION_PROFILE = f"""
CREATE TABLE geolocation_profile AS
SELECT COUNT(*) AS rows_total,
       (SELECT COUNT(*) FROM (SELECT DISTINCT * FROM geolocation)) AS distinct_rows,
       COUNT(DISTINCT geolocation_zip_code_prefix) AS zip_prefixes,
       SUM(geolocation_lat NOT BETWEEN {BRAZIL_LAT[0]} AND {BRAZIL_LAT[1]}
           OR geolocation_lng NOT BETWEEN {BRAZIL_LNG[0]} AND {BRAZIL_LNG[1]}) AS rows_outside_brazil
FROM geolocation
"""


def write_column_metadata(connection: sqlite3.Connection) -> None:
    connection.execute("CREATE TABLE column_metadata (table_name TEXT, column_name TEXT, is_pii INTEGER)")
    for table in READABLE_TABLES:
        for row in connection.execute(f"PRAGMA table_info({table})").fetchall():
            column = row[1]
            connection.execute(
                "INSERT INTO column_metadata VALUES (?, ?, ?)", (table, column, int((table, column) in PII_COLUMNS))
            )


def derive_tables(
    connection: sqlite3.Connection,
    keep_geolocation: bool = False,
    *,
    bounds: tuple[float, float, float, float] = (*BRAZIL_LAT, *BRAZIL_LNG),
    window: tuple[str, str] = (WINDOW_FIRST_MONTH, WINDOW_LAST_MONTH),
) -> None:
    """Build the derived tables from the raw ones. The raw geolocation table is profiled, then dropped (D15)."""
    connection.create_function("haversine_km", 4, haversine_km, deterministic=True)
    connection.execute(ZIP_CENTROIDS, bounds)
    connection.execute(GEOLOCATION_PROFILE)
    connection.execute(LATEST_REVIEWS)
    connection.execute(ORDER_FACTS, window)
    connection.execute(ORDER_DISTANCE)
    connection.execute(ORDER_SELLER_FACTS)
    for statement in INDEXES:
        connection.execute(statement)
    write_column_metadata(connection)
    if not keep_geolocation:
        connection.execute("DROP TABLE geolocation")
