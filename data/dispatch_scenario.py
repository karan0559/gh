"""Reproducible parcel records for a fictional Bengaluru dispatch operation."""

from __future__ import annotations

import random
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from data.olist_fixture import build_rows, hex_id, write_rows
from scripts.derive_real_data import derive_tables
from scripts.load_real_data import build
from tools.dataset import DISPATCH_WINDOW

# City, postcode, coordinates, typical carrier leg in days, daily order volume.
LANES = {
    "MH": ("Pune", "411001", 18.52, 73.86, 2, 12),
    "DL": ("Delhi", "110001", 28.61, 77.21, 4, 9),
    "TG": ("Hyderabad", "500001", 17.39, 78.49, 2, 8),
}
ORIGIN = ("Bengaluru", "560001", 12.97, 77.59)
AS_OF = date(2026, 11, 6)


def _timestamp(day: date, hour: int) -> str:
    return f"{day.isoformat()} {hour:02d}:00:00"


def _travel_days(rng: random.Random, day: date, state: str, seller: int, transit: int) -> tuple[int, int]:
    handoff = rng.choices((1, 2, 3), (68, 27, 5))[0]
    transit += rng.choices((-1, 0, 1, 2), (12, 56, 28, 4))[0]
    # Two different patterns for the investigation to discover from the timestamps.
    if day.month == 10 and 7 <= day.day <= 25:
        if state == "MH" and seller in (0, 1) and rng.random() < 0.64:
            handoff += rng.choice((2, 3, 4))
        if state == "DL" and rng.random() < 0.57:
            transit += rng.choice((2, 3, 4))
    return handoff, transit


def build_dispatch_database(raw_dir: Path, database: Path) -> None:
    """Build an independent database with the existing order schema and governed metrics."""
    rng = random.Random(2610)
    tables = build_rows(orders_per_day=0)
    orders = tables["olist_orders_dataset.csv"][1]
    items = tables["olist_order_items_dataset.csv"][1]
    customers = tables["olist_customers_dataset.csv"][1]
    payments = tables["olist_order_payments_dataset.csv"][1]
    reviews = tables["olist_order_reviews_dataset.csv"][1]
    origin_city, origin_zip, origin_lat, origin_lng = ORIGIN
    sellers = [hex_id("dispatch-seller", i) for i in range(6)]
    tables["olist_sellers_dataset.csv"][1][:] = [[seller, origin_zip, origin_city, "KA"] for seller in sellers]
    tables["olist_geolocation_dataset.csv"][1][:] = [
        [origin_zip, origin_lat, origin_lng, origin_city, "KA"],
        *[[postal, lat, lng, city, code] for code, (city, postal, lat, lng, _, _) in LANES.items()],
    ]
    products = tables["olist_products_dataset.csv"][1]
    categories = ("home_goods", "accessories", "stationery")
    for index, product in enumerate(products):
        product[1] = categories[index % len(categories)]
    tables["product_category_name_translation.csv"][1][:] = [[name, name] for name in categories]

    day, end = DISPATCH_WINDOW
    while day <= end:
        for state, (city, postal, _, _, typical_transit, volume) in LANES.items():
            daily_orders = volume + rng.randint(-3, 4) - (2 if day.weekday() >= 5 else 0)
            for _ in range(daily_orders):
                number = len(orders) + 1
                order_id = hex_id("dispatch-order", number)
                customer_id = hex_id("dispatch-customer", number)
                seller = rng.choices(range(len(sellers)), (25, 22, 18, 15, 12, 8))[0]
                cutoff = day + timedelta(days=2)
                promised = day + timedelta(days=typical_transit + rng.choice((2, 3)))
                handoff_days, transit_days = _travel_days(rng, day, state, seller, typical_transit)
                handoff = day + timedelta(days=handoff_days)
                delivered = handoff + timedelta(days=transit_days)
                canceled = rng.random() < 0.027
                status = "canceled" if canceled else "delivered" if delivered <= AS_OF else "shipped"
                orders.append(
                    [
                        order_id,
                        customer_id,
                        status,
                        _timestamp(day, 11),
                        _timestamp(day, 12),
                        "" if canceled or handoff > AS_OF else _timestamp(handoff, 10),
                        _timestamp(delivered, 17) if status == "delivered" else "",
                        _timestamp(promised, 0),
                    ]
                )
                customers.append([customer_id, customer_id, postal, city, state])
                price = rng.randrange(349, 3499, 50)
                freight = rng.choice((49, 69, 89, 109))
                items.append(
                    [
                        order_id,
                        1,
                        rng.choice(products)[0],
                        sellers[seller],
                        _timestamp(cutoff, 23),
                        price,
                        freight,
                    ]
                )
                if not canceled:
                    payments.append([order_id, 1, rng.choice(("credit_card", "upi")), 1, price + freight])
                if status == "delivered" and delivered < AS_OF and rng.random() < 0.42:
                    score = rng.choice((1, 2, 3, 4)) if delivered > promised else rng.choice((3, 4, 5, 5))
                    review_day = delivered + timedelta(days=1)
                    reviews.append(
                        [
                            hex_id("dispatch-review", number),
                            order_id,
                            score,
                            "",
                            "",
                            _timestamp(review_day, 9),
                            _timestamp(review_day, 12),
                        ]
                    )
        day += timedelta(days=1)

    build(write_rows(raw_dir, tables), database, derive=False)
    months = (DISPATCH_WINDOW[0].strftime("%Y-%m"), DISPATCH_WINDOW[1].strftime("%Y-%m"))
    with closing(sqlite3.connect(database)) as connection, connection:
        derive_tables(connection, bounds=(6, 38, 68, 98), window=months)
