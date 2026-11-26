"""A small, deterministic dataset in the Olist CSV format, for tests and CI. It contains no real data.

    python -m data.olist_fixture OUT_DIR
    python scripts/load_real_data.py --raw OUT_DIR --db OUT_DIR/olist.db

The patterns below exist only so the tools have something to find in tests (a slower transit leg to RJ, one seller
that hands orders over late, a lateness spike in Feb and Mar 2018, low reviews on late orders). They are fixture
properties, never product claims: findings about the business come from the real data (docs/FINDINGS.md).
Standard library only.
"""

from __future__ import annotations

import csv
import datetime
import hashlib
import random
import sys
from pathlib import Path

SEED = 7
FIRST_DAY = datetime.date(2016, 10, 1)
LAST_DAY = datetime.date(2018, 9, 15)
STATES = {  # state: (zip prefix, lat, lng, extra transit days, share of orders)
    "SP": ("01001", -23.55, -46.63, 0, 0.45),
    "RJ": ("20001", -22.90, -43.20, 6, 0.20),
    "MG": ("30001", -19.92, -43.94, 1, 0.15),
    "RS": ("90001", -30.03, -51.23, 3, 0.08),
    "PR": ("80001", -25.43, -49.27, 1, 0.07),
    "BA": ("40001", -12.97, -38.50, 7, 0.05),
}
SELLER_STATES = ["SP"] * 8 + ["PR", "PR", "MG", "MG"]
SLOW_SELLER = 3  # index of the seller that hands orders to the carrier late
CATEGORIES = [("beleza_saude", "health_beauty"), ("esporte_lazer", "sports_leisure"), ("informatica", "computers")]


def hex_id(kind: str, number: int) -> str:
    return hashlib.md5(f"{kind}-{number}".encode()).hexdigest()


def _stamp(day: datetime.date, hour: int = 10) -> str:
    return f"{day.isoformat()} {hour:02d}:00:00"


def _pick_state(rng: random.Random) -> str:
    roll, total = rng.random(), 0.0
    for state, (*_, share) in STATES.items():
        total += share
        if roll < total:
            return state
    return "SP"


def _spike(day: datetime.date) -> int:
    return 5 if datetime.date(2018, 2, 1) <= day <= datetime.date(2018, 3, 31) else 0


def build_rows(orders_per_day: float = 4.0, seed: int = SEED) -> dict[str, tuple[list[str], list[list[object]]]]:
    rng = random.Random(seed)
    sellers = [hex_id("seller", i) for i in range(len(SELLER_STATES))]
    products = [hex_id("product", i) for i in range(30)]
    tables: dict[str, list[list[object]]] = {
        name: [] for name in ("orders", "items", "payments", "reviews", "customers")
    }
    day, number = FIRST_DAY, 0
    while day <= LAST_DAY:
        for _ in range(rng.randint(0, int(2 * orders_per_day))):
            number += 1
            _add_order(rng, number, day, sellers, products, tables)
        day += datetime.timedelta(days=1)
    return {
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
            tables["orders"],
        ),
        "olist_order_items_dataset.csv": (
            ["order_id", "order_item_id", "product_id", "seller_id", "shipping_limit_date", "price", "freight_value"],
            tables["items"],
        ),
        "olist_order_payments_dataset.csv": (
            ["order_id", "payment_sequential", "payment_type", "payment_installments", "payment_value"],
            tables["payments"],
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
            tables["reviews"],
        ),
        "olist_customers_dataset.csv": (
            ["customer_id", "customer_unique_id", "customer_zip_code_prefix", "customer_city", "customer_state"],
            tables["customers"],
        ),
        "olist_sellers_dataset.csv": (
            ["seller_id", "seller_zip_code_prefix", "seller_city", "seller_state"],
            [
                [seller, STATES[state][0], f"city {state.lower()}", state]
                for seller, state in zip(sellers, SELLER_STATES)
            ],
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
            [[product, CATEGORIES[i % 3][0], 40, 300, 1, 500, 20, 10, 15] for i, product in enumerate(products)],
        ),
        "product_category_name_translation.csv": (
            ["product_category_name", "product_category_name_english"],
            [list(pair) for pair in CATEGORIES],
        ),
        "olist_geolocation_dataset.csv": (
            [
                "geolocation_zip_code_prefix",
                "geolocation_lat",
                "geolocation_lng",
                "geolocation_city",
                "geolocation_state",
            ],
            [
                [zip_prefix, lat, lng, f"city {state.lower()}", state]
                for state, (zip_prefix, lat, lng, *_) in STATES.items()
            ],
        ),
    }


def _add_order(
    rng: random.Random,
    number: int,
    day: datetime.date,
    sellers: list[str],
    products: list[str],
    tables: dict[str, list[list[object]]],
) -> None:
    order_id, customer_id = hex_id("order", number), hex_id("customer", number)
    state = _pick_state(rng)
    zip_prefix, _, _, transit_extra, _ = STATES[state]
    tables["customers"].append(
        [customer_id, hex_id("person", number % 900), zip_prefix, f"city {state.lower()}", state]
    )
    estimated = day + datetime.timedelta(days=20)
    roll = rng.random()
    if roll < 0.01:  # never fulfilled: no items, like most real 'unavailable' orders
        tables["orders"].append(
            [order_id, customer_id, "unavailable", _stamp(day), _stamp(day, 11), "", "", _stamp(estimated, 0)]
        )
        return
    seller_index = rng.randrange(len(sellers))
    two_sellers = rng.random() < 0.03
    hand_over_days = rng.randint(1, 3) + (4 if seller_index == SLOW_SELLER else 0)
    transit_days = rng.randint(4, 14) + transit_extra + _spike(day)
    carrier = day + datetime.timedelta(days=hand_over_days)
    delivered = carrier + datetime.timedelta(days=transit_days)
    if roll < 0.02:
        status, delivered_text = "canceled", ""
    elif delivered > LAST_DAY:
        status, delivered_text = "shipped", ""
    else:
        status, delivered_text = "delivered", _stamp(delivered, 15)
    tables["orders"].append(
        [
            order_id,
            customer_id,
            status,
            _stamp(day),
            _stamp(day, 11),
            _stamp(carrier, 9),
            delivered_text,
            _stamp(estimated, 0),
        ]
    )
    chosen = [seller_index] + ([(seller_index + 1) % len(sellers)] if two_sellers else [])
    total = 0.0
    for item_number, chosen_seller in enumerate(chosen, 1):
        price, freight = round(rng.uniform(20, 300), 2), round(rng.uniform(5, 40), 2)
        total += price + freight
        limit = day + datetime.timedelta(days=3)
        tables["items"].append(
            [order_id, item_number, rng.choice(products), sellers[chosen_seller], _stamp(limit, 23), price, freight]
        )
    tables["payments"].append([order_id, 1, rng.choice(["credit_card", "boleto"]), 1, round(total, 2)])
    if status != "delivered" or rng.random() < 0.05:
        return
    late = delivered > estimated
    score = rng.choice([1, 1, 2, 3]) if late else rng.choice([3, 4, 5, 5, 5])
    review_day = delivered + datetime.timedelta(days=1)
    tables["reviews"].append(
        [hex_id("review", number), order_id, score, "", "", _stamp(review_day, 0), _stamp(review_day, 12)]
    )


def write_fixture(out_dir: Path, orders_per_day: float = 4.0, seed: int = SEED) -> Path:
    return write_rows(out_dir, build_rows(orders_per_day, seed))


def write_rows(out_dir: Path, tables: dict[str, tuple[list[str], list[list[object]]]]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, (header, rows) in tables.items():
        with (out_dir / name).open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(header)
            writer.writerows(rows)
    return out_dir


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("var/olist_fixture")
    print(f"wrote {write_fixture(target)}")
