"""Write docs/DATA_PROFILE.md from the Olist database. Every figure in it comes from a query shown beside it.

python scripts/profile_real_data.py [--db data/olist.db] [--out docs/DATA_PROFILE.md]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.report_sql import Check, open_readonly, render_check  # noqa: E402

DEFAULT_DB = ROOT / "data" / "olist.db"
DEFAULT_OUT = ROOT / "docs" / "DATA_PROFILE.md"

SECTIONS: list[tuple[str, list[Check]]] = [
    (
        "Source files",
        [
            Check(
                "Rows loaded per table",
                "SELECT table_name, source_file, rows_loaded, unparsed_cells, substr(sha256, 1, 12) AS sha256_prefix\n"
                "FROM load_manifest ORDER BY rows_loaded DESC",
                "Unparsed cells are numbers that did not parse; they are stored as NULL. The hash identifies the "
                "exact file version loaded.",
            ),
        ],
    ),
    (
        "Dates",
        [
            Check(
                "Purchase date range",
                "SELECT MIN(order_purchase_timestamp) AS first_purchase,"
                " MAX(order_purchase_timestamp) AS last_purchase,"
                "\n       MAX(order_delivered_customer_date) AS last_delivery,"
                " MAX(order_estimated_delivery_date) AS last_estimate\nFROM orders",
            ),
            Check(
                "Orders per purchase month",
                "SELECT substr(order_purchase_timestamp, 1, 7) AS month, COUNT(*) AS orders,\n"
                "       SUM(order_status = 'delivered') AS delivered, SUM(order_status = 'shipped') AS shipped,\n"
                "       SUM(order_status IN ('canceled', 'unavailable')) AS cancelled_or_unavailable\n"
                "FROM orders GROUP BY month ORDER BY month",
                "The first and last months are nearly empty, and 2016-11 has no orders at all. Monthly rates outside "
                "2017-01 to 2018-08 rest on too few orders (decision D9).",
            ),
            Check(
                "Timestamp formats",
                "SELECT 'orders.order_estimated_delivery_date' AS column_name,"
                " substr(order_estimated_delivery_date, 12)"
                " AS time_part, COUNT(*) AS n\nFROM orders GROUP BY time_part\nUNION ALL\n"
                "SELECT 'order_reviews.review_creation_date', substr(review_creation_date, 12), COUNT(*)\n"
                "FROM order_reviews GROUP BY 2",
                "Estimated delivery is a date with no time, so lateness is compared by calendar date (decision D2).",
            ),
        ],
    ),
    (
        "Order status",
        [
            Check(
                "Status distribution",
                "SELECT order_status, COUNT(*) AS orders,\n"
                "       ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM orders), 2) AS pct\n"
                "FROM orders GROUP BY order_status ORDER BY orders DESC",
            ),
            Check(
                "Status against delivery date",
                "SELECT order_status, SUM(order_delivered_customer_date IS NULL) AS no_delivery_date,\n"
                "       SUM(order_delivered_customer_date IS NOT NULL) AS has_delivery_date\n"
                "FROM orders GROUP BY order_status ORDER BY order_status",
                "Delivered orders without a delivery date, and cancelled orders with one, are flagged (D6).",
            ),
        ],
    ),
    (
        "Null rates for key columns",
        [
            Check(
                "orders",
                "SELECT COUNT(*) AS rows_total,\n"
                "       ROUND(100.0 * AVG(order_approved_at IS NULL), 2) AS approved_null_pct,\n"
                "       ROUND(100.0 * AVG(order_delivered_carrier_date IS NULL), 2) AS carrier_null_pct,\n"
                "       ROUND(100.0 * AVG(order_delivered_customer_date IS NULL), 2) AS delivered_null_pct,\n"
                "       ROUND(100.0 * AVG(order_estimated_delivery_date IS NULL), 2) AS estimate_null_pct\n"
                "FROM orders",
            ),
            Check(
                "order_reviews",
                "SELECT COUNT(*) AS rows_total, ROUND(100.0 * AVG(review_score IS NULL), 2) AS score_null_pct,\n"
                "       ROUND(100.0 * AVG(review_comment_title IS NULL), 2) AS title_null_pct,\n"
                "       ROUND(100.0 * AVG(review_comment_message IS NULL), 2) AS message_null_pct\n"
                "FROM order_reviews",
            ),
            Check(
                "products",
                "SELECT COUNT(*) AS rows_total, SUM(product_category_name IS NULL) AS no_category,\n"
                "       SUM(product_weight_g IS NULL) AS no_weight, SUM(product_weight_g = 0) AS zero_weight,\n"
                "       SUM(product_length_cm IS NULL) AS no_length\nFROM products",
            ),
        ],
    ),
    (
        "Duplicates",
        [
            Check(
                "Key uniqueness",
                "SELECT (SELECT COUNT(*) - COUNT(DISTINCT order_id) FROM orders) AS duplicate_order_ids,\n"
                "       (SELECT COUNT(*) - COUNT(DISTINCT customer_id) FROM customers) AS duplicate_customer_ids,\n"
                "       (SELECT COUNT(*) - COUNT(DISTINCT seller_id) FROM sellers) AS duplicate_seller_ids,\n"
                "       (SELECT COUNT(*) - COUNT(DISTINCT product_id) FROM products) AS duplicate_product_ids,\n"
                "       (SELECT COUNT(*) FROM (SELECT 1 FROM order_items GROUP BY order_id, order_item_id"
                " HAVING COUNT(*) > 1)) AS duplicate_item_keys,\n"
                "       (SELECT COUNT(*) FROM (SELECT 1 FROM order_payments GROUP BY order_id, payment_sequential"
                " HAVING COUNT(*) > 1)) AS duplicate_payment_keys",
            ),
            Check(
                "Customers: one customer_id per order",
                "SELECT COUNT(*) AS customer_ids, COUNT(DISTINCT customer_unique_id) AS distinct_people\n"
                "FROM customers",
                "customer_id is per order; customer_unique_id identifies the person. Repeat buyers are counted by "
                "customer_unique_id (D8).",
            ),
            Check(
                "Orders per person",
                "SELECT orders_per_person, COUNT(*) AS people\n"
                "FROM (SELECT customer_unique_id, COUNT(*) AS orders_per_person FROM customers"
                " GROUP BY customer_unique_id)\nGROUP BY orders_per_person ORDER BY orders_per_person",
            ),
            Check(
                "Reviews",
                "SELECT COUNT(*) AS review_rows, COUNT(DISTINCT review_id) AS distinct_review_ids,\n"
                "       COUNT(DISTINCT order_id) AS orders_reviewed,\n"
                "       (SELECT COUNT(*) FROM (SELECT 1 FROM order_reviews GROUP BY order_id HAVING COUNT(*) > 1))"
                " AS orders_with_several_reviews,\n"
                "       (SELECT COUNT(*) FROM (SELECT order_id FROM order_reviews GROUP BY order_id"
                " HAVING MIN(review_score) <> MAX(review_score))) AS orders_whose_reviews_disagree,\n"
                "       (SELECT COUNT(*) FROM (SELECT 1 FROM order_reviews GROUP BY review_id"
                " HAVING COUNT(DISTINCT order_id) > 1)) AS review_ids_on_several_orders\nFROM order_reviews",
                "One score per order is needed; the latest review is used (D4).",
            ),
            Check(
                "Geolocation",
                "SELECT COUNT(*) AS rows_total, (SELECT COUNT(*) FROM (SELECT DISTINCT * FROM geolocation))"
                " AS distinct_rows,\n       COUNT(DISTINCT geolocation_zip_code_prefix) AS zip_prefixes\n"
                "FROM geolocation",
                "Many rows per zip prefix; distances use one averaged point per prefix (D7).",
            ),
        ],
    ),
    (
        "Orphans and missing links",
        [
            Check(
                "Foreign keys",
                "SELECT\n"
                "  (SELECT COUNT(*) FROM orders o WHERE NOT EXISTS"
                " (SELECT 1 FROM customers c WHERE c.customer_id = o.customer_id)) AS orders_without_customer,\n"
                "  (SELECT COUNT(*) FROM order_items i WHERE NOT EXISTS"
                " (SELECT 1 FROM orders o WHERE o.order_id = i.order_id)) AS items_without_order,\n"
                "  (SELECT COUNT(*) FROM order_items i WHERE NOT EXISTS"
                " (SELECT 1 FROM products p WHERE p.product_id = i.product_id)) AS items_without_product,\n"
                "  (SELECT COUNT(*) FROM order_items i WHERE NOT EXISTS"
                " (SELECT 1 FROM sellers s WHERE s.seller_id = i.seller_id)) AS items_without_seller,\n"
                "  (SELECT COUNT(*) FROM order_payments p WHERE NOT EXISTS"
                " (SELECT 1 FROM orders o WHERE o.order_id = p.order_id)) AS payments_without_order,\n"
                "  (SELECT COUNT(*) FROM order_reviews r WHERE NOT EXISTS"
                " (SELECT 1 FROM orders o WHERE o.order_id = r.order_id)) AS reviews_without_order",
            ),
            Check(
                "Orders missing a child row",
                "SELECT\n"
                "  (SELECT COUNT(*) FROM orders o WHERE NOT EXISTS"
                " (SELECT 1 FROM order_items i WHERE i.order_id = o.order_id)) AS orders_without_items,\n"
                "  (SELECT COUNT(*) FROM orders o WHERE NOT EXISTS"
                " (SELECT 1 FROM order_payments p WHERE p.order_id = o.order_id)) AS orders_without_payment,\n"
                "  (SELECT COUNT(*) FROM orders o WHERE NOT EXISTS"
                " (SELECT 1 FROM order_reviews r WHERE r.order_id = o.order_id)) AS orders_without_review",
            ),
            Check(
                "Orders without items, by status",
                "SELECT o.order_status, COUNT(*) AS orders FROM orders o\n"
                "WHERE NOT EXISTS (SELECT 1 FROM order_items i WHERE i.order_id = o.order_id)\n"
                "GROUP BY o.order_status ORDER BY orders DESC",
            ),
            Check(
                "Zip prefixes with no geolocation",
                "SELECT (SELECT COUNT(*) FROM customers WHERE customer_zip_code_prefix NOT IN"
                " (SELECT zip_prefix FROM zip_centroids)) AS customers_without_location,\n"
                "       (SELECT COUNT(*) FROM sellers WHERE seller_zip_code_prefix NOT IN"
                " (SELECT zip_prefix FROM zip_centroids)) AS sellers_without_location",
            ),
            Check(
                "Categories",
                "SELECT COUNT(DISTINCT product_category_name) AS categories,\n"
                "       (SELECT GROUP_CONCAT(name, ', ') FROM"
                " (SELECT DISTINCT product_category_name AS name FROM products"
                "\n         WHERE product_category_name IS NOT NULL AND product_category_name NOT IN"
                " (SELECT product_category_name FROM category_translation))) AS without_english_name\nFROM products",
            ),
        ],
    ),
    (
        "Timestamp inconsistencies",
        [
            Check(
                "Out-of-order timestamps in orders",
                "SELECT\n"
                "  SUM(order_approved_at < order_purchase_timestamp) AS approved_before_purchase,\n"
                "  SUM(order_delivered_carrier_date < order_purchase_timestamp) AS to_carrier_before_purchase,\n"
                "  SUM(order_delivered_carrier_date < order_approved_at) AS to_carrier_before_approval,\n"
                "  SUM(order_delivered_customer_date < order_delivered_carrier_date) AS delivered_before_carrier,\n"
                "  SUM(order_delivered_customer_date < order_purchase_timestamp) AS delivered_before_purchase,\n"
                "  SUM(order_estimated_delivery_date < date(order_purchase_timestamp)) AS estimate_before_purchase\n"
                "FROM orders",
                "Flagged in order_facts.flag_timestamp_order, not removed (D5).",
            ),
            Check(
                "Review timing",
                "SELECT SUM(date(r.review_creation_date) < date(o.order_purchase_timestamp))"
                " AS review_before_purchase,\n"
                "       SUM(r.review_answer_timestamp < r.review_creation_date) AS answered_before_created\n"
                "FROM order_reviews r JOIN orders o ON o.order_id = r.order_id",
            ),
            Check(
                "Latest review written before the order arrived (delivered orders)",
                "SELECT SUM(review_before_delivery) AS reviewed_before_arrival, COUNT(review_before_delivery)"
                " AS delivered_with_review,\n"
                "       ROUND(100.0 * AVG(review_before_delivery), 2) AS pct\nFROM order_facts WHERE is_delivered = 1",
                "A review written before arrival is likely about a late order. This matters for H1 (D11).",
            ),
        ],
    ),
    (
        "Money",
        [
            Check(
                "Item prices and freight (BRL)",
                "SELECT MIN(price) AS min_price, MAX(price) AS max_price, ROUND(AVG(price), 2) AS avg_price,\n"
                "       MIN(freight_value) AS min_freight, MAX(freight_value) AS max_freight,\n"
                "       SUM(freight_value = 0) AS zero_freight_items\nFROM order_items",
            ),
            Check(
                "Payment types",
                "SELECT payment_type, COUNT(*) AS payments, SUM(payment_value = 0) AS zero_value\n"
                "FROM order_payments GROUP BY payment_type ORDER BY payments DESC",
            ),
            Check(
                "Payments against items plus freight",
                "SELECT SUM(flag_payment_mismatch) AS orders_more_than_a_centavo_apart,\n"
                "       COUNT(payment_value) AS orders_with_payment\nFROM order_facts",
                "Kept and flagged (D10). Revenue metrics use item prices, not payments.",
            ),
        ],
    ),
    (
        "Geography",
        [
            Check(
                "States",
                "SELECT (SELECT COUNT(DISTINCT customer_state) FROM customers) AS customer_states,\n"
                "       (SELECT COUNT(DISTINCT seller_state) FROM sellers) AS seller_states",
            ),
            Check(
                "Sellers by state (top 5)",
                "SELECT seller_state, COUNT(*) AS sellers FROM sellers GROUP BY seller_state"
                " ORDER BY sellers DESC LIMIT 5",
            ),
            Check(
                "Geolocation points outside Brazil",
                "SELECT COUNT(*) AS rows_outside FROM geolocation\n"
                "WHERE geolocation_lat NOT BETWEEN -33.8 AND 5.3 OR geolocation_lng NOT BETWEEN -73.99 AND -34.7",
            ),
        ],
    ),
    (
        "Derived table order_facts",
        [
            Check(
                "Coverage and flags",
                "SELECT COUNT(*) AS orders, SUM(is_delivered) AS delivered, SUM(is_cancelled) AS cancelled,\n"
                "       SUM(flag_no_items) AS no_items, SUM(flag_timestamp_order) AS timestamp_order,\n"
                "       SUM(flag_status_date) AS status_date, SUM(flag_payment_mismatch) AS payment_mismatch,\n"
                "       SUM(flag_outside_window) AS outside_window\nFROM order_facts",
            ),
            Check(
                "Lateness by definition (delivered orders)",
                "SELECT COUNT(*) AS delivered,\n"
                "       SUM(delivered_ts > estimated_date || ' 00:00:00') AS late_by_timestamp,\n"
                "       SUM(is_late) AS late_by_calendar_date, ROUND(100.0 * AVG(is_late), 2) AS late_pct\n"
                "FROM order_facts WHERE is_delivered = 1",
                "The timestamp rule counts an order delivered on the promised day as late. The calendar-date rule "
                "does not, and is used (D2).",
            ),
            Check(
                "Distance coverage",
                "SELECT SUM(seller_count = 1) AS single_seller_orders, SUM(distance_km IS NOT NULL) AS with_distance,\n"
                "       ROUND(AVG(distance_km), 1) AS avg_km, ROUND(MAX(distance_km), 1) AS max_km\nFROM order_facts",
            ),
        ],
    ),
]

HEADER = """# Data profile: Olist Brazilian E-Commerce

Generated by `python scripts/profile_real_data.py` from `data/olist.db`. Do not edit by hand: rerun the script.
Every figure below comes from the query shown with it. Cleaning decisions (D1, D2, ...) are in
[DATA_DECISIONS.md](DATA_DECISIONS.md).

Source: https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce (CC BY-NC-SA 4.0). Currency is BRL.
"""


def build_report(db_path: Path) -> str:
    connection = open_readonly(db_path)
    try:
        parts = [HEADER]
        for section, checks in SECTIONS:
            parts.append(f"## {section}\n")
            parts.extend(render_check(connection, check) for check in checks)
        return "\n".join(parts)
    finally:
        connection.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    args.out.write_text(build_report(args.db), encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
