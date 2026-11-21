"""Loader and derived-table tests on a tiny hand-written fixture in the Olist CSV format. No real data is used."""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

import pytest

from scripts.derive_real_data import haversine_km
from scripts.load_real_data import TABLES, build, parse_cell

ORDERS = [
    # order_id, customer_id, status, purchase, approved, carrier, delivered, estimated
    (
        "o1",
        "c1",
        "delivered",
        "2018-03-01 10:00:00",
        "2018-03-01 11:00:00",
        "2018-03-02 09:00:00",
        "2018-03-10 15:00:00",
        "2018-03-10 00:00:00",
    ),  # delivered on the promised day: on time
    (
        "o2",
        "c2",
        "delivered",
        "2018-03-02 10:00:00",
        "2018-03-02 11:00:00",
        "2018-03-01 09:00:00",
        "2018-03-20 08:00:00",
        "2018-03-15 00:00:00",
    ),  # 5 days late; carrier before purchase
    ("o3", "c3", "canceled", "2018-03-03 10:00:00", "", "", "", "2018-03-20 00:00:00"),  # no items
    (
        "o4",
        "c1",
        "delivered",
        "2016-10-05 10:00:00",
        "2016-10-05 11:00:00",
        "2016-10-06 09:00:00",
        "",
        "2016-10-20 00:00:00",
    ),  # delivered without a date; outside the window
]
CSV_ROWS: dict[str, tuple[list[str], list[tuple[object, ...]]]] = {
    "olist_orders_dataset.csv": (
        [
            "order_id",
            "customer_id",
            "order_status",
            "order_purchase_timestamp",
            "order_approved_at",
            "order_delivered_carrier_date",
            "order_delivered_customer_date",
            "order_estimated_delivery_date",
        ],
        ORDERS,
    ),
    "olist_order_items_dataset.csv": (
        ["order_id", "order_item_id", "product_id", "seller_id", "shipping_limit_date", "price", "freight_value"],
        [
            ("o1", 1, "p1", "s1", "2018-03-05 00:00:00", "80.00", "20.00"),
            ("o2", 1, "p1", "s1", "2018-03-05 00:00:00", "50.00", "10.00"),
            ("o2", 2, "p2", "s2", "2018-03-05 00:00:00", "abc", "5.00"),  # unparsable price
            ("o4", 1, "p2", "s2", "2016-10-07 00:00:00", "30.00", "3.00"),
        ],
    ),
    "olist_order_payments_dataset.csv": (
        ["order_id", "payment_sequential", "payment_type", "payment_installments", "payment_value"],
        [("o1", 1, "credit_card", 1, "100.00"), ("o2", 1, "boleto", 1, "65.00"), ("o4", 1, "voucher", 1, "40.00")],
    ),
    "olist_order_reviews_dataset.csv": (
        [
            "review_id",
            "order_id",
            "review_score",
            "review_comment_title",
            "review_comment_message",
            "review_creation_date",
            "review_answer_timestamp",
        ],
        [
            ("r1", "o1", 5, "", "ótimo, chegou\nno prazo", "2018-03-11 00:00:00", "2018-03-12 10:00:00"),
            ("r2", "o2", 4, "", "", "2018-03-16 00:00:00", "2018-03-16 10:00:00"),
            ("r3", "o2", 1, "atraso", "", "2018-03-18 00:00:00", "2018-03-18 10:00:00"),  # latest for o2
        ],
    ),
    "olist_customers_dataset.csv": (
        ["customer_id", "customer_unique_id", "customer_zip_code_prefix", "customer_city", "customer_state"],
        [
            ("c1", "u1", "01001", "sao paulo", "SP"),
            ("c2", "u2", "20001", "rio de janeiro", "RJ"),
            ("c3", "u1", "01001", "sao paulo", "SP"),
        ],
    ),
    "olist_sellers_dataset.csv": (
        ["seller_id", "seller_zip_code_prefix", "seller_city", "seller_state"],
        [("s1", "01001", "sao paulo", "SP"), ("s2", "99999", "nowhere", "SP")],
    ),
    "olist_products_dataset.csv": (
        [
            "product_id",
            "product_category_name",
            "product_name_lenght",
            "product_description_lenght",
            "product_photos_qty",
            "product_weight_g",
            "product_length_cm",
            "product_height_cm",
            "product_width_cm",
        ],
        [("p1", "beleza_saude", 40, 200, 1, 500, 10, 10, 10), ("p2", "", "", "", "", "", "", "", "")],
    ),
    "product_category_name_translation.csv": (
        ["product_category_name", "product_category_name_english"],
        [("beleza_saude", "health_beauty")],
    ),
    "olist_geolocation_dataset.csv": (
        ["geolocation_zip_code_prefix", "geolocation_lat", "geolocation_lng", "geolocation_city", "geolocation_state"],
        [
            ("01001", "-23.55", "-46.63", "sao paulo", "SP"),
            ("01001", "-23.57", "-46.65", "sao paulo", "SP"),
            ("01001", "40.0", "-46.6", "sao paulo", "SP"),  # outside Brazil: left out of the centroid
            ("20001", "-22.90", "-43.20", "rio de janeiro", "RJ"),
        ],
    ),
}


def write_fixture(folder: Path, skip: str | None = None, header_override: dict[str, list[str]] | None = None) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name, (header, rows) in CSV_ROWS.items():
        if name == skip:
            continue
        with (folder / name).open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow((header_override or {}).get(name, header))
            writer.writerows(rows)


@pytest.fixture(scope="module")
def olist(tmp_path_factory: pytest.TempPathFactory) -> sqlite3.Connection:
    folder = tmp_path_factory.mktemp("olist")
    write_fixture(folder / "raw")
    build(folder / "raw", folder / "olist.db")
    connection = sqlite3.connect(folder / "olist.db")
    connection.row_factory = sqlite3.Row
    return connection


def fact(connection: sqlite3.Connection, order_id: str) -> sqlite3.Row:
    return connection.execute("SELECT * FROM order_facts WHERE order_id = ?", (order_id,)).fetchone()


def test_parse_cell():
    assert parse_cell("", "REAL") == (None, True)
    assert parse_cell(" 12.50 ", "REAL") == (12.5, True)
    assert parse_cell("3", "INTEGER") == (3, True)
    assert parse_cell("3.5", "INTEGER") == (None, False)
    assert parse_cell("abc", "REAL") == (None, False)
    assert parse_cell("01001", "TEXT") == ("01001", True)


def test_every_row_is_loaded_and_unparsed_cells_are_counted(olist):
    manifest = {row["table_name"]: row for row in olist.execute("SELECT * FROM load_manifest")}
    assert set(manifest) == {table.name for table in TABLES}
    for table in TABLES:
        assert manifest[table.name]["rows_loaded"] == len(CSV_ROWS[table.file][1])
    assert manifest["order_items"]["unparsed_cells"] == 1
    assert (
        olist.execute("SELECT price FROM order_items WHERE order_id = 'o2' AND order_item_id = 2").fetchone()[0] is None
    )


def test_blank_cells_become_null_zip_codes_keep_leading_zeros_and_columns_are_renamed(olist):
    assert olist.execute("SELECT order_approved_at FROM orders WHERE order_id = 'o3'").fetchone()[0] is None
    assert (
        olist.execute("SELECT customer_zip_code_prefix FROM customers WHERE customer_id = 'c1'").fetchone()[0]
        == "01001"
    )
    assert olist.execute("SELECT product_name_length FROM products WHERE product_id = 'p1'").fetchone()[0] == 40


def test_multiline_review_text_survives(olist):
    message = olist.execute("SELECT review_comment_message FROM order_reviews WHERE review_id = 'r1'").fetchone()[0]
    assert message == "ótimo, chegou\nno prazo"


def test_every_order_is_kept_in_order_facts(olist):
    assert olist.execute("SELECT COUNT(*) FROM order_facts").fetchone()[0] == len(ORDERS)


def test_lateness_is_by_calendar_date(olist):
    assert fact(olist, "o1")["is_late"] == 0  # delivered at 15:00 on the promised day
    assert fact(olist, "o2")["is_late"] == 1
    assert fact(olist, "o2")["days_late"] == 5
    assert fact(olist, "o3")["is_late"] is None  # cancelled: no lateness value


def test_status_and_date_conflicts_are_flagged_not_dropped(olist):
    o4 = fact(olist, "o4")
    assert (o4["is_delivered"], o4["flag_status_date"], o4["flag_outside_window"]) == (0, 1, 1)
    assert fact(olist, "o2")["flag_timestamp_order"] == 1
    o3 = fact(olist, "o3")
    assert (o3["flag_no_items"], o3["is_cancelled"], o3["item_count"]) == (1, 1, 0)


def test_the_latest_review_is_used(olist):
    o2 = fact(olist, "o2")
    assert (o2["review_score"], o2["review_count"]) == (1, 2)
    assert o2["review_before_delivery"] == 1  # written on 18 Mar, delivered on 20 Mar


def test_payment_mismatch_is_flagged(olist):
    assert fact(olist, "o1")["flag_payment_mismatch"] == 0  # 100.00 paid for 80 + 20
    assert fact(olist, "o4")["flag_payment_mismatch"] == 1  # 40.00 paid for 30 + 3


def test_distance_uses_centroids_inside_brazil_and_single_seller_orders_only(olist):
    centroid = olist.execute("SELECT lat, source_rows FROM zip_centroids WHERE zip_prefix = '01001'").fetchone()
    assert centroid["source_rows"] == 2
    assert centroid["lat"] == pytest.approx(-23.56)
    assert fact(olist, "o1")["distance_km"] == pytest.approx(0.0, abs=0.01)  # same zip prefix
    assert fact(olist, "o2")["distance_km"] is None  # two sellers


def test_freight_share_is_freight_over_items_plus_freight(olist):
    assert fact(olist, "o1")["freight_share"] == pytest.approx(0.2)


def test_haversine_known_distance():
    # Sao Paulo to Rio de Janeiro city centres: about 360 km in a straight line.
    assert haversine_km(-23.55, -46.63, -22.90, -43.20) == pytest.approx(357, abs=10)
    assert haversine_km(None, 0.0, 0.0, 0.0) is None


def test_missing_file_is_reported(tmp_path):
    write_fixture(tmp_path / "raw", skip="olist_sellers_dataset.csv")
    with pytest.raises(FileNotFoundError, match="olist_sellers_dataset.csv"):
        build(tmp_path / "raw", tmp_path / "olist.db")
    assert not (tmp_path / "olist.db").exists()


def test_unexpected_header_is_refused_and_no_database_is_left(tmp_path):
    header = ["seller_id", "zip", "seller_city", "seller_state"]
    write_fixture(tmp_path / "raw", header_override={"olist_sellers_dataset.csv": header})
    with pytest.raises(ValueError, match="does not match"):
        build(tmp_path / "raw", tmp_path / "olist.db")
    assert not (tmp_path / "olist.db").exists()
    assert not (tmp_path / "olist.db.building").exists()


def test_raw_geolocation_is_profiled_then_dropped(olist):
    profile = olist.execute("SELECT * FROM geolocation_profile").fetchone()
    assert (profile["rows_total"], profile["zip_prefixes"], profile["rows_outside_brazil"]) == (4, 2, 1)
    assert olist.execute("SELECT 1 FROM sqlite_master WHERE name = 'geolocation'").fetchone() is None


def test_geolocation_can_be_kept(tmp_path):
    write_fixture(tmp_path / "raw")
    build(tmp_path / "raw", tmp_path / "olist.db", keep_geolocation=True)
    connection = sqlite3.connect(tmp_path / "olist.db")
    assert connection.execute("SELECT COUNT(*) FROM geolocation").fetchone()[0] == 4
    connection.close()


def test_order_seller_facts_carry_the_order_outcome(olist):
    rows = olist.execute(
        "SELECT seller_id, is_late, review_score, customer_state, seller_count, items_price FROM order_seller_facts"
        " WHERE order_id = 'o2' ORDER BY seller_id"
    ).fetchall()
    assert [tuple(row) for row in rows] == [("s1", 1, 1, "RJ", 2, 50.0), ("s2", 1, 1, "RJ", 2, None)]


def test_column_metadata_lists_readable_tables_and_flags_pii(olist):
    rows = {(row[0], row[1]): row[2] for row in olist.execute("SELECT * FROM column_metadata")}
    assert rows[("customers", "customer_unique_id")] == 1
    assert rows[("customers", "customer_city")] == 1
    assert rows[("order_facts", "is_late")] == 0
    assert rows[("order_reviews", "review_comment_message")] == 0  # blocked as free text in tools/schema.py
    tables = {table for table, _ in rows}
    assert not tables & {"geolocation", "zip_centroids", "load_manifest", "geolocation_profile", "column_metadata"}
