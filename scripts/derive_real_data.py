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


ZIP_CENTROIDS = f"""
CREATE TABLE zip_centroids AS
SELECT geolocation_zip_code_prefix AS zip_prefix, AVG(geolocation_lat) AS lat, AVG(geolocation_lng) AS lng,
       COUNT(*) AS source_rows
FROM geolocation
WHERE geolocation_lat BETWEEN {BRAZIL_LAT[0]} AND {BRAZIL_LAT[1]}
  AND geolocation_lng BETWEEN {BRAZIL_LNG[0]} AND {BRAZIL_LNG[1]}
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

ORDER_SELLER_FACTS = """
CREATE TABLE order_seller_facts AS
SELECT i.order_id, i.seller_id, s.seller_state, s.seller_zip_code_prefix AS seller_zip_prefix,
       COUNT(*) AS item_count, SUM(i.price) AS items_price, SUM(i.freight_value) AS freight_value,
       MAX(i.shipping_limit_date) AS shipping_limit_date
FROM order_items i
JOIN sellers s ON s.seller_id = i.seller_id
GROUP BY i.order_id, i.seller_id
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
    CASE WHEN substr(o.order_purchase_timestamp, 1, 7) BETWEEN '{WINDOW_FIRST_MONTH}' AND '{WINDOW_LAST_MONTH}'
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

SELLER_DISTANCE = """
ALTER TABLE order_seller_facts ADD COLUMN distance_km REAL;
UPDATE order_seller_facts SET distance_km = (
    SELECT haversine_km(cz.lat, cz.lng, sz.lat, sz.lng)
    FROM order_facts f
    JOIN zip_centroids cz ON cz.zip_prefix = f.customer_zip_prefix
    JOIN zip_centroids sz ON sz.zip_prefix = order_seller_facts.seller_zip_prefix
    WHERE f.order_id = order_seller_facts.order_id
);
"""

INDEXES = (
    "CREATE UNIQUE INDEX ix_zip_centroids ON zip_centroids(zip_prefix)",
    "CREATE UNIQUE INDEX ix_order_review_latest ON order_review_latest(order_id)",
    "CREATE UNIQUE INDEX ix_order_facts ON order_facts(order_id)",
    "CREATE INDEX ix_order_facts_month ON order_facts(purchase_month)",
    "CREATE INDEX ix_order_facts_state ON order_facts(customer_state)",
    "CREATE INDEX ix_order_seller_facts_seller ON order_seller_facts(seller_id)",
    "CREATE INDEX ix_order_seller_facts_order ON order_seller_facts(order_id)",
)


def derive_tables(connection: sqlite3.Connection) -> None:
    """Build zip_centroids, order_review_latest, order_seller_facts and order_facts from the raw tables."""
    connection.create_function("haversine_km", 4, haversine_km, deterministic=True)
    connection.execute(ZIP_CENTROIDS)
    connection.execute(LATEST_REVIEWS)
    connection.execute(ORDER_SELLER_FACTS)
    connection.execute(ORDER_FACTS)
    for statement in INDEXES:
        connection.execute(statement)
    connection.execute(ORDER_DISTANCE)
    connection.executescript(SELLER_DISTANCE)
