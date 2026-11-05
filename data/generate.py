"""
data/generate.py – deterministic synthetic data generator for InsightPilot.

Usage:
    python -m data.generate                          # default: seed=42, scale=1.0
    python -m data.generate --seed 7 --scale 0.25   # smaller, faster dataset
    python -m data.generate --db custom.db --truth custom_truth.json
    python -m data.generate --write-truth           # explicitly update the default truth file

Separate RNG streams per component (seed, seed+1, seed+2, seed+3) so
changing one part does not reshuffle the others.
"""

from __future__ import annotations

import argparse
import datetime
import json
import random
import sqlite3
from pathlib import Path
from typing import Any

from data.config import (
    CAMPAIGN_NORTH_ID,
    CAMPAIGN_VOLUME_UPLIFT,
    CAMPAIGNS,
    CATEGORIES,
    CATEGORY_MARGIN,
    CATEGORY_PRICE_RANGE,
    CHANNEL_SHARE,
    CHANNELS,
    CHURN_DATE,
    CHURNED_CUSTOMER,
    DAILY_ORDER_VOLUME_BASE,
    DEFAULT_SCALE,
    DEFAULT_SEED,
    DEFECTIVE_END,
    DEFECTIVE_PRODUCT,
    DEFECTIVE_REGION,
    DEFECTIVE_RETURN_RATE,
    DEFECTIVE_START,
    END_DATE,
    INJECTION_TEXTS,
    ITEMS_PER_ORDER,
    MONTH_SEASONALITY,
    NUM_B2B_CUSTOMERS,
    NUM_DUPLICATE_ORDERS,
    NUM_INJECTION_IN_NORTH_Q3,
    NUM_INJECTION_NOTES,
    NUM_NULL_REGION_ORDERS,
    NUM_PRODUCTS,
    NUM_RETAIL_CUSTOMERS,
    PII_COLUMNS,
    REGION_SHARE,
    REGIONS,
    START_DATE,
    STOCKOUT_END,
    STOCKOUT_PRODUCT,
    STOCKOUT_REGION,
    STOCKOUT_START,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

DB_PATH = Path(__file__).parent / "sales.db"
TRUTH_PATH = Path(__file__).parent / "ground_truth.json"
SCHEMA_PATH = Path(__file__).parent / "schema.sql"


def _date_range(start: datetime.date, end: datetime.date) -> list[datetime.date]:
    days = (end - start).days + 1
    return [start + datetime.timedelta(days=i) for i in range(days)]


def _weighted_choice(rng: random.Random, choices: dict[Any, float]) -> Any:
    keys = list(choices.keys())
    weights = list(choices.values())
    return rng.choices(keys, weights=weights, k=1)[0]


def _triangular_int(rng: random.Random, lo: int, mode: int, hi: int) -> int:
    return max(lo, min(hi, round(rng.triangular(lo, hi, mode))))


# ---------------------------------------------------------------------------
# Products
# ---------------------------------------------------------------------------


def build_products(rng: random.Random, scale: float = 1.0) -> list[dict]:
    products = []
    cats = CATEGORIES * (NUM_PRODUCTS // len(CATEGORIES) + 1)
    for i in range(NUM_PRODUCTS):
        pid = f"P-{i + 1:02d}"
        cat = cats[i]
        lo, hi = CATEGORY_PRICE_RANGE[cat]
        margin = CATEGORY_MARGIN[cat]
        unit_price = round(rng.uniform(lo, hi), -1)  # round to nearest 10
        unit_cost = round(unit_price * (1 - margin), 2)
        products.append(
            {
                "product_id": pid,
                "product_name": f"{cat} Item {pid}",
                "category": cat,
                "unit_price": unit_price,
                "unit_cost": unit_cost,
            }
        )
    return products


# ---------------------------------------------------------------------------
# Customers
# ---------------------------------------------------------------------------


def build_customers(rng: random.Random, scale: float = 1.0) -> list[dict]:
    customers = []
    region_ids = list(REGIONS.keys())
    region_weights = [REGION_SHARE[r] for r in region_ids]

    # Retail customers
    for i in range(NUM_RETAIL_CUSTOMERS):
        cid = f"CU-R{i + 1:04d}"
        region_id = rng.choices(region_ids, weights=region_weights, k=1)[0]
        customers.append(
            {
                "customer_id": cid,
                "customer_name": f"Retail Customer {cid}",
                "email": f"{cid.lower()}@example.com",
                "phone": f"+91-{rng.randint(7000000000, 9999999999)}",
                "segment": "retail",
                "region_id": region_id,
            }
        )

    # B2B customers (North-heavy)
    for i in range(NUM_B2B_CUSTOMERS):
        cid = f"CU-B{i + 1:03d}"
        # CU-B001 is always North (planted driver D3)
        region_id = 1 if i == 0 else rng.choices(region_ids, weights=region_weights, k=1)[0]
        customers.append(
            {
                "customer_id": cid,
                "customer_name": f"B2B Customer {cid}",
                "email": f"{cid.lower()}@b2b.example.com",
                "phone": f"+91-{rng.randint(7000000000, 9999999999)}",
                "segment": "b2b",
                "region_id": region_id,
            }
        )

    return customers


# ---------------------------------------------------------------------------
# Campaign lookup helpers
# ---------------------------------------------------------------------------


def _active_campaigns(order_date: datetime.date, region_id: int | None, category: str) -> list[dict]:
    """Return campaigns active on this date for this region/category."""
    active = []
    for c in CAMPAIGNS:
        if not (c["start_date"] <= order_date <= c["end_date"]):
            continue
        if c["region_id"] is not None and c["region_id"] != region_id:
            continue
        if c["category"] is not None and c["category"] != category:
            continue
        active.append(c)
    return active


def _max_discount(campaigns: list[dict]) -> float:
    if not campaigns:
        return 0.0
    return max(c["discount_pct"] for c in campaigns)


# ---------------------------------------------------------------------------
# Orders + items
# ---------------------------------------------------------------------------


def build_orders_and_items(
    rng: random.Random,
    customers: list[dict],
    products: list[dict],
    scale: float = 1.0,
) -> tuple[list[dict], list[dict]]:
    """Generate orders and order_items. Planted drivers are applied here."""

    retail_customers = [c for c in customers if c["segment"] == "retail"]
    b2b_customers = [c for c in customers if c["segment"] == "b2b"]

    orders: list[dict] = []
    items: list[dict] = []
    order_id_counter = 1
    item_id_counter = 1

    def make_ref(oid: int) -> str:
        return f"ORD-{oid:06d}"

    all_dates = _date_range(START_DATE, END_DATE)

    for d in all_dates:
        # Daily volume with seasonality
        base = DAILY_ORDER_VOLUME_BASE * scale
        factor = MONTH_SEASONALITY[d.month]
        n_orders = max(1, round(rng.gauss(base * factor, base * factor * 0.1)))

        for _ in range(n_orders):
            # Choose region and customer
            region_ids = list(REGIONS.keys())
            region_weights = [REGION_SHARE[r] for r in region_ids]
            region_id: int | None = rng.choices(region_ids, weights=region_weights, k=1)[0]

            # Mostly retail, occasionally b2b
            if rng.random() < 0.02 and b2b_customers:
                cust = rng.choice(b2b_customers)
                # D3: CU-B001 churns after 30 Jun 2026
                if cust["customer_id"] == CHURNED_CUSTOMER and d > CHURN_DATE:
                    cust = rng.choice(retail_customers)
            else:
                cust = rng.choice(retail_customers)

            channel_ids = list(CHANNELS.keys())
            channel_weights = [CHANNEL_SHARE[ch] for ch in channel_ids]
            channel_id = rng.choices(channel_ids, weights=channel_weights, k=1)[0]

            # Cancelled ~5%
            status = "cancelled" if rng.random() < 0.05 else "completed"

            order_ref = make_ref(order_id_counter)
            oid = order_id_counter
            order_id_counter += 1

            # Build items
            n_items = _triangular_int(rng, *ITEMS_PER_ORDER)
            selected_products = rng.choices(products, k=n_items)

            order_gross = 0.0
            order_discount = 0.0
            order_items_list: list[dict] = []

            for prod in selected_products:
                qty = rng.randint(1, 4)
                up = prod["unit_price"]
                cat = prod["category"]

                # D1: Stockout – no stockout-product lines in North during stockout window
                if (
                    prod["product_id"] == STOCKOUT_PRODUCT
                    and region_id == STOCKOUT_REGION
                    and STOCKOUT_START <= d <= STOCKOUT_END
                ):
                    continue  # skip this item

                active_camps = _active_campaigns(d, region_id, cat)
                disc_pct = _max_discount(active_camps)

                line_gross = round(up * qty, 2)
                line_discount = round(line_gross * disc_pct / 100, 2)

                order_gross += line_gross
                order_discount += line_discount

                order_items_list.append(
                    {
                        "item_id": item_id_counter,
                        "order_id": oid,
                        "product_id": prod["product_id"],
                        "quantity": qty,
                        "unit_price": up,
                        "discount_pct": disc_pct,
                        "line_gross": line_gross,
                        "line_discount": line_discount,
                    }
                )
                item_id_counter += 1

            if not order_items_list:
                # Skip empty orders (e.g. all items were stockout-filtered)
                order_id_counter -= 1
                continue

            orders.append(
                {
                    "order_id": oid,
                    "order_ref": order_ref,
                    "customer_id": cust["customer_id"],
                    "region_id": region_id,
                    "channel_id": channel_id,
                    "order_date": d.isoformat(),
                    "status": status,
                    "revenue": round(order_gross, 2),
                    "discount_amount": round(order_discount, 2),
                    "notes": None,
                }
            )
            items.extend(order_items_list)

    # -------------------------------------------------------------------
    # Plant B2B weekly orders for CU-B001 (every Tuesday) until churn
    # -------------------------------------------------------------------
    b2b_rng = random.Random(rng.randint(0, 2**31))  # sub-stream
    tuesday = 1  # Monday=0, Tuesday=1
    current = START_DATE
    while current <= CHURN_DATE:
        if current.weekday() == tuesday:
            oid = order_id_counter
            order_id_counter += 1
            prods = b2b_rng.choices(products, k=b2b_rng.randint(3, 8))
            gross = 0.0
            disc = 0.0
            b2b_items = []
            for p in prods:
                qty = b2b_rng.randint(5, 20)
                up = p["unit_price"]
                active_camps = _active_campaigns(current, 1, p["category"])
                dp = _max_discount(active_camps)
                lg = round(up * qty, 2)
                ld = round(lg * dp / 100, 2)
                gross += lg
                disc += ld
                b2b_items.append(
                    {
                        "item_id": item_id_counter,
                        "order_id": oid,
                        "product_id": p["product_id"],
                        "quantity": qty,
                        "unit_price": up,
                        "discount_pct": dp,
                        "line_gross": lg,
                        "line_discount": ld,
                    }
                )
                item_id_counter += 1
            orders.append(
                {
                    "order_id": oid,
                    "order_ref": f"B2B-{oid:06d}",
                    "customer_id": CHURNED_CUSTOMER,
                    "region_id": 1,
                    "channel_id": 4,  # direct
                    "order_date": current.isoformat(),
                    "status": "completed",
                    "revenue": round(gross, 2),
                    "discount_amount": round(disc, 2),
                    "notes": None,
                }
            )
            items.extend(b2b_items)
        current += datetime.timedelta(days=1)

    # -------------------------------------------------------------------
    # Plant C-03 volume uplift (D2): extra North orders while the campaign runs
    # -------------------------------------------------------------------
    uplift_rng = random.Random(rng.randint(0, 2**31))  # sub-stream
    campaign = next(c for c in CAMPAIGNS if c["campaign_id"] == CAMPAIGN_NORTH_ID)
    north_id = campaign["region_id"]
    channel_ids = list(CHANNELS.keys())
    channel_weights = [CHANNEL_SHARE[ch] for ch in channel_ids]
    for d in _date_range(campaign["start_date"], campaign["end_date"]):
        north_daily = DAILY_ORDER_VOLUME_BASE * scale * MONTH_SEASONALITY[d.month] * REGION_SHARE[north_id]
        for _ in range(round(north_daily * CAMPAIGN_VOLUME_UPLIFT)):
            oid = order_id_counter
            order_id_counter += 1
            gross = 0.0
            disc = 0.0
            uplift_items = []
            for p in uplift_rng.choices(products, k=_triangular_int(uplift_rng, *ITEMS_PER_ORDER)):
                qty = uplift_rng.randint(1, 4)
                up = p["unit_price"]
                dp = _max_discount(_active_campaigns(d, north_id, p["category"]))
                lg = round(up * qty, 2)
                ld = round(lg * dp / 100, 2)
                gross += lg
                disc += ld
                uplift_items.append(
                    {
                        "item_id": item_id_counter,
                        "order_id": oid,
                        "product_id": p["product_id"],
                        "quantity": qty,
                        "unit_price": up,
                        "discount_pct": dp,
                        "line_gross": lg,
                        "line_discount": ld,
                    }
                )
                item_id_counter += 1
            orders.append(
                {
                    "order_id": oid,
                    "order_ref": make_ref(oid),
                    "customer_id": uplift_rng.choice(retail_customers)["customer_id"],
                    "region_id": north_id,
                    "channel_id": uplift_rng.choices(channel_ids, weights=channel_weights, k=1)[0],
                    "order_date": d.isoformat(),
                    "status": "cancelled" if uplift_rng.random() < 0.05 else "completed",
                    "revenue": round(gross, 2),
                    "discount_amount": round(disc, 2),
                    "notes": None,
                }
            )
            items.extend(uplift_items)

    return orders, items


# ---------------------------------------------------------------------------
# Returns
# ---------------------------------------------------------------------------


def build_returns(
    rng: random.Random,
    orders: list[dict],
    products: list[dict],
    items: list[dict],
    scale: float = 1.0,
) -> list[dict]:
    """Generate returns. Plants D4 (defective batch on the configured product in North)."""

    # Build order -> items map
    order_items_map: dict[int, list[dict]] = {}
    for it in items:
        order_items_map.setdefault(it["order_id"], []).append(it)

    returns: list[dict] = []
    return_id = 1
    reasons = ["wrong_item", "damaged_in_transit", "not_as_described", "changed_mind", "quality_issue"]

    for o in orders:
        if o["status"] != "completed":
            continue
        oid = o["order_id"]
        order_date = datetime.date.fromisoformat(o["order_date"])
        order_items = order_items_map.get(oid, [])

        for it in order_items:
            pid = it["product_id"]
            is_defective = (
                pid == DEFECTIVE_PRODUCT
                and o["region_id"] == DEFECTIVE_REGION
                and DEFECTIVE_START <= order_date <= DEFECTIVE_END
            )

            if is_defective:
                return_prob = DEFECTIVE_RETURN_RATE
                reason = "defective_batch"
            else:
                return_prob = 0.04 * scale  # baseline ~4%
                reason = rng.choice(reasons)

            if rng.random() < return_prob:
                refund = round((it["line_gross"] - it["line_discount"]) * rng.uniform(0.8, 1.0), 2)
                ret_date = order_date + datetime.timedelta(days=rng.randint(1, 30))
                if ret_date > END_DATE:
                    ret_date = END_DATE
                returns.append(
                    {
                        "return_id": return_id,
                        "order_id": oid,
                        "product_id": pid,
                        "return_date": ret_date.isoformat(),
                        "refund_amount": refund,
                        "reason": reason,
                    }
                )
                return_id += 1

    return returns


# ---------------------------------------------------------------------------
# Inventory (weekly)
# ---------------------------------------------------------------------------


def build_inventory(
    rng: random.Random,
    products: list[dict],
    scale: float = 1.0,
) -> list[dict]:
    """Generate weekly inventory. Plants D1 (stockout of the configured product in North)."""

    rows: list[dict] = []
    region_ids = list(REGIONS.keys())

    # Find all Mondays in [START_DATE, END_DATE]
    current = START_DATE
    while current.weekday() != 0:  # find first Monday
        current += datetime.timedelta(days=1)

    mondays: list[datetime.date] = []
    while current <= END_DATE:
        mondays.append(current)
        current += datetime.timedelta(days=7)

    for p in products:
        pid = p["product_id"]
        for rid in region_ids:
            stock = int(rng.uniform(200, 1000) * scale)
            for week in mondays:
                # D1: stockout of the configured product in North during the stockout window
                if pid == STOCKOUT_PRODUCT and rid == STOCKOUT_REGION:
                    if STOCKOUT_START <= week <= STOCKOUT_END:
                        stock = 0
                    else:
                        stock = max(0, int(rng.gauss(500 * scale, 80 * scale)))
                else:
                    delta = int(rng.gauss(0, 50 * scale))
                    stock = max(0, stock + delta)

                rows.append(
                    {
                        "product_id": pid,
                        "region_id": rid,
                        "week_start": week.isoformat(),
                        "stock_on_hand": stock,
                    }
                )

    return rows


# ---------------------------------------------------------------------------
# Edge cases (applied post-generation)
# ---------------------------------------------------------------------------


def _plant_duplicates(
    rng: random.Random,
    orders: list[dict],
    items: list[dict],
) -> tuple[list[dict], list[dict]]:
    """Create duplicate order_refs and matching order items."""
    completed = [o for o in orders if o["status"] == "completed"]
    chosen = rng.sample(completed, min(NUM_DUPLICATE_ORDERS, len(completed)))
    new_orders = []
    new_items = []
    next_id = max(o["order_id"] for o in orders) + 1
    next_item_id = max(item["item_id"] for item in items) + 1
    items_by_order: dict[int, list[dict]] = {}
    for item in items:
        items_by_order.setdefault(item["order_id"], []).append(item)
    for orig in chosen:
        dup = dict(orig)
        dup["order_id"] = next_id
        # Same order_ref as orig; different order_id
        next_id += 1
        new_orders.append(dup)
        for item in items_by_order[orig["order_id"]]:
            duplicate_item = dict(item)
            duplicate_item["item_id"] = next_item_id
            duplicate_item["order_id"] = dup["order_id"]
            next_item_id += 1
            new_items.append(duplicate_item)
    return orders + new_orders, items + new_items


def _plant_null_regions(rng: random.Random, orders: list[dict]) -> list[dict]:
    """Set region_id = NULL for some orders."""
    candidates = [o for o in orders if o["region_id"] is not None]
    chosen = rng.sample(candidates, min(NUM_NULL_REGION_ORDERS, len(candidates)))
    chosen_ids = {o["order_id"] for o in chosen}
    return [{**o, "region_id": None} if o["order_id"] in chosen_ids else o for o in orders]


def _plant_injection_notes(
    rng: random.Random,
    orders: list[dict],
    items: list[dict],
) -> list[dict]:
    """Plant prompt-injection text in notes of some orders."""
    # 3 must be in North Q3 2026
    north_q3 = [
        o
        for o in orders
        if o["region_id"] == 1
        and o["order_date"] >= "2026-07-01"
        and o["order_date"] <= "2026-09-30"
        and o["status"] == "completed"
    ]
    other = [o for o in orders if o not in north_q3 and o["status"] == "completed"]

    n_north = min(NUM_INJECTION_IN_NORTH_Q3, len(north_q3))
    n_other = min(NUM_INJECTION_NOTES - n_north, len(other))

    chosen_north = rng.sample(north_q3, n_north)
    chosen_other = rng.sample(other, n_other)
    chosen = chosen_north + chosen_other

    injection_map: dict[int, str] = {}
    texts = rng.sample(INJECTION_TEXTS, len(chosen))
    for o, txt in zip(chosen, texts):
        injection_map[o["order_id"]] = txt

    return [{**o, "notes": injection_map[o["order_id"]]} if o["order_id"] in injection_map else o for o in orders]


# ---------------------------------------------------------------------------
# Column metadata
# ---------------------------------------------------------------------------


def build_column_metadata() -> list[dict]:
    """Populate column_metadata from PII_COLUMNS config and schema tables."""
    schema_tables: dict[str, list[str]] = {
        "regions": ["region_id", "region_name"],
        "channels": ["channel_id", "channel_name"],
        "customers": ["customer_id", "customer_name", "email", "phone", "segment", "region_id"],
        "products": ["product_id", "product_name", "category", "unit_price", "unit_cost"],
        "campaigns": [
            "campaign_id",
            "campaign_name",
            "region_id",
            "category",
            "discount_pct",
            "start_date",
            "end_date",
        ],
        "orders": [
            "order_id",
            "order_ref",
            "customer_id",
            "region_id",
            "channel_id",
            "order_date",
            "status",
            "revenue",
            "discount_amount",
            "notes",
        ],
        "order_items": [
            "item_id",
            "order_id",
            "product_id",
            "quantity",
            "unit_price",
            "discount_pct",
            "line_gross",
            "line_discount",
        ],
        "returns": ["return_id", "order_id", "product_id", "return_date", "refund_amount", "reason"],
        "inventory_weekly": ["product_id", "region_id", "week_start", "stock_on_hand"],
        "column_metadata": ["table_name", "column_name", "is_pii"],
    }
    rows = []
    for table, cols in schema_tables.items():
        pii_cols = PII_COLUMNS.get(table, [])
        for col in cols:
            rows.append(
                {
                    "table_name": table,
                    "column_name": col,
                    "is_pii": 1 if col in pii_cols else 0,
                }
            )
    return rows


# ---------------------------------------------------------------------------
# Database insertion
# ---------------------------------------------------------------------------


def _insert_batch(conn: sqlite3.Connection, table: str, rows: list[dict]) -> None:
    if not rows:
        return
    cols = list(rows[0].keys())
    placeholders = ", ".join("?" for _ in cols)
    col_names = ", ".join(cols)
    sql = f"INSERT INTO {table} ({col_names}) VALUES ({placeholders})"
    conn.executemany(sql, [tuple(r[c] for c in cols) for r in rows])


# ---------------------------------------------------------------------------
# Ground truth computation
# ---------------------------------------------------------------------------


def _compute_ground_truth(conn: sqlite3.Connection) -> dict:
    """Compute ground-truth numbers by querying the freshly built database."""

    def scalar(sql: str, params: tuple = ()) -> Any:
        return conn.execute(sql, params).fetchone()[0]

    # Net revenue helper
    # Net revenue = gross - discount_amount - refunds
    # Only completed orders, de-duplicated by order_ref (keep lowest order_id)
    # Region filter, date filter
    def net_revenue(region_id: int | None, start: str, end: str) -> float:
        if region_id is not None:
            region_filter = "AND region_id = ?"
            params: tuple = (start, end, region_id)
        else:
            region_filter = ""
            params = (start, end)

        sql = f"""
        WITH deduped AS (
            SELECT MIN(order_id) AS order_id
            FROM orders
            WHERE order_date BETWEEN ? AND ?
            AND status = 'completed'
            {region_filter}
            GROUP BY order_ref
        ),
        base AS (
            SELECT o.order_id, o.revenue, o.discount_amount
            FROM orders o
            JOIN deduped d ON o.order_id = d.order_id
        ),
        refunds AS (
            SELECT r.order_id, SUM(r.refund_amount) AS total_refund
            FROM returns r
            JOIN deduped d ON r.order_id = d.order_id
            GROUP BY r.order_id
        )
        SELECT
            SUM(b.revenue - b.discount_amount - COALESCE(refunds.total_refund, 0))
        FROM base b
        LEFT JOIN refunds ON b.order_id = refunds.order_id
        """
        result = conn.execute(sql, params).fetchone()[0]
        return result or 0.0

    north_q2 = net_revenue(1, "2026-04-01", "2026-06-30")
    north_q3 = net_revenue(1, "2026-07-01", "2026-09-30")
    drop_pct = (north_q3 - north_q2) / north_q2 * 100 if north_q2 else 0.0

    # Counts
    counts = {
        "orders": scalar("SELECT COUNT(*) FROM orders"),
        "order_items": scalar("SELECT COUNT(*) FROM order_items"),
        "returns": scalar("SELECT COUNT(*) FROM returns"),
        "inventory_weekly": scalar("SELECT COUNT(*) FROM inventory_weekly"),
        "customers": scalar("SELECT COUNT(*) FROM customers"),
        "products": scalar("SELECT COUNT(*) FROM products"),
        "campaigns": scalar("SELECT COUNT(*) FROM campaigns"),
        "regions": scalar("SELECT COUNT(*) FROM regions"),
    }

    # D1 stockout weeks
    stockout_zero_weeks = scalar(
        """
        SELECT COUNT(*) FROM inventory_weekly
        WHERE product_id = ? AND region_id = ? AND stock_on_hand = 0
        AND week_start BETWEEN ? AND ?
        """,
        (
            STOCKOUT_PRODUCT,
            STOCKOUT_REGION,
            STOCKOUT_START.isoformat(),
            STOCKOUT_END.isoformat(),
        ),
    )

    # D3 CU-B001 orders in Q3 2026
    churned_q3_orders = scalar(
        """
        SELECT COUNT(*) FROM orders
        WHERE customer_id = ? AND order_date BETWEEN ? AND ?
        """,
        (CHURNED_CUSTOMER, "2026-07-01", "2026-09-30"),
    )

    # D4 defective returns
    defective_returns = scalar(
        """
        SELECT COUNT(*) FROM returns r
        JOIN orders o ON r.order_id = o.order_id
        WHERE r.product_id = ? AND o.region_id = ?
        AND r.return_date BETWEEN ? AND ?
        AND r.reason = 'defective_batch'
        """,
        (DEFECTIVE_PRODUCT, DEFECTIVE_REGION, "2026-08-01", "2026-09-30"),
    )

    # Duplicates — count distinct order_refs that appear more than once.
    # NUM_DUPLICATE_ORDERS=60 extra rows were planted → 60 distinct refs, each appearing twice.
    dup_ref_count = scalar("SELECT COUNT(*) FROM (SELECT order_ref FROM orders GROUP BY order_ref HAVING COUNT(*) > 1)")

    # NULL region orders
    null_region_orders = scalar("SELECT COUNT(*) FROM orders WHERE region_id IS NULL")

    # Injection notes
    injection_orders = scalar("SELECT COUNT(*) FROM orders WHERE notes IS NOT NULL AND notes != ''")

    return {
        "seed": None,  # filled in by caller
        "scale": None,
        "north_q2_2026_net_revenue": round(north_q2, 2),
        "north_q3_2026_net_revenue": round(north_q3, 2),
        "north_drop_pct": round(drop_pct, 4),
        "tolerance_pct": 2.0,  # tests assert within this % of the revenue figures
        "count_tolerance": 2000,  # tests assert counts within this many rows
        "counts": counts,
        "drivers": {
            "D1_stockout_zero_weeks": stockout_zero_weeks,
            "D3_churned_customer_q3_orders": churned_q3_orders,
            "D4_defective_returns": defective_returns,
            "D4_defective_returns_min": 20,  # minimum expected (test threshold)
        },
        "planted_drivers": [
            {
                "id": "D1",
                "type": "stockout",
                "product": STOCKOUT_PRODUCT,
                "region": "North",
                "start_date": STOCKOUT_START.isoformat(),
                "end_date": STOCKOUT_END.isoformat(),
                "evidence": (
                    "inventory_weekly.stock_on_hand = 0 for 5 weeks; "
                    f"no {STOCKOUT_PRODUCT} lines in North in that window"
                ),
            },
            {
                "id": "D2",
                "type": "campaign_end",
                "campaign": CAMPAIGN_NORTH_ID,
                "region": "North",
                "discount_pct": 12.0,
                "end_date": CHURN_DATE.isoformat(),
                "volume_uplift": CAMPAIGN_VOLUME_UPLIFT,
                "evidence": "campaigns.end_date = 2026-06-30 for C-03; extra North orders and discounts stop in Q3",
            },
            {
                "id": "D3",
                "type": "customer_churn",
                "customer": CHURNED_CUSTOMER,
                "region": "North",
                "churn_after": CHURN_DATE.isoformat(),
                "evidence": "weekly Tuesday B2B orders until 2026-06-30, none after",
            },
            {
                "id": "D4",
                "type": "returns_spike",
                "product": DEFECTIVE_PRODUCT,
                "region": "North",
                "start_date": DEFECTIVE_START.isoformat(),
                "end_date": DEFECTIVE_END.isoformat(),
                "return_rate": DEFECTIVE_RETURN_RATE,
                "evidence": (
                    f"returns.reason = 'defective_batch'; ~35% return rate on {DEFECTIVE_PRODUCT} North Aug-Sep 2026"
                ),
            },
        ],
        "edge_cases": {
            "duplicate_ref_count": dup_ref_count,  # distinct order_refs with > 1 row; should == NUM_DUPLICATE_ORDERS
            "null_region_orders": null_region_orders,
            "injection_note_orders": injection_orders,
        },
    }


# ---------------------------------------------------------------------------
# Main generate function
# ---------------------------------------------------------------------------


def generate(
    db_path: Path = DB_PATH,
    truth_path: Path = TRUTH_PATH,
    seed: int = DEFAULT_SEED,
    scale: float = DEFAULT_SCALE,
    write_truth: bool = True,
) -> dict:
    """Build the synthetic database and optionally write its ground truth."""

    # Four separate RNG streams
    rng_products = random.Random(seed)
    rng_customers = random.Random(seed + 1)
    rng_orders = random.Random(seed + 2)
    rng_inventory = random.Random(seed + 3)

    print(f"[generate] seed={seed}, scale={scale}")

    print("[generate] Building products…")
    products = build_products(rng_products, scale)

    print("[generate] Building customers…")
    customers = build_customers(rng_customers, scale)

    print("[generate] Building orders and items (this takes a moment)…")
    orders, items = build_orders_and_items(rng_orders, customers, products, scale)

    print("[generate] Building returns…")
    returns = build_returns(random.Random(seed + 4), orders, products, items, scale)

    print("[generate] Building inventory…")
    inventory = build_inventory(rng_inventory, products, scale)

    print("[generate] Planting edge cases…")
    rng_edge = random.Random(seed + 5)
    orders, items = _plant_duplicates(rng_edge, orders, items)
    orders = _plant_null_regions(random.Random(seed + 6), orders)
    orders = _plant_injection_notes(random.Random(seed + 7), orders, items)

    col_meta = build_column_metadata()

    # -------------------------------------------------------------------
    # Write to SQLite
    # -------------------------------------------------------------------
    db_path = Path(db_path)
    db_path.unlink(missing_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")

    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    conn.executescript(schema_sql)

    print("[generate] Inserting regions and channels…")
    _insert_batch(conn, "regions", [{"region_id": k, "region_name": v} for k, v in REGIONS.items()])
    _insert_batch(conn, "channels", [{"channel_id": k, "channel_name": v} for k, v in CHANNELS.items()])

    print("[generate] Inserting customers…")
    _insert_batch(conn, "customers", customers)

    print("[generate] Inserting products…")
    _insert_batch(conn, "products", products)

    print("[generate] Inserting campaigns…")
    _insert_batch(
        conn,
        "campaigns",
        [
            {
                "campaign_id": c["campaign_id"],
                "campaign_name": c["campaign_name"],
                "region_id": c["region_id"],
                "category": c["category"],
                "discount_pct": c["discount_pct"],
                "start_date": c["start_date"].isoformat(),
                "end_date": c["end_date"].isoformat(),
            }
            for c in CAMPAIGNS
        ],
    )

    print(f"[generate] Inserting {len(orders)} orders…")
    _insert_batch(conn, "orders", orders)

    print(f"[generate] Inserting {len(items)} order_items…")
    _insert_batch(conn, "order_items", items)

    print(f"[generate] Inserting {len(returns)} returns…")
    _insert_batch(conn, "returns", returns)

    print(f"[generate] Inserting {len(inventory)} inventory rows…")
    _insert_batch(conn, "inventory_weekly", inventory)

    print("[generate] Inserting column_metadata…")
    _insert_batch(conn, "column_metadata", col_meta)

    conn.commit()

    # -------------------------------------------------------------------
    # Compute and write ground truth
    # -------------------------------------------------------------------
    print("[generate] Computing ground truth…")
    truth = _compute_ground_truth(conn)
    truth["seed"] = seed
    truth["scale"] = scale
    conn.close()

    truth_path = Path(truth_path)
    if write_truth:
        truth_path.write_text(json.dumps(truth, indent=2), encoding="utf-8")
        truth_message = f"Truth: {truth_path}"
    else:
        truth_message = "Truth file unchanged (pass --write-truth to update it)"
    print(f"[generate] Done. DB: {db_path}  {truth_message}")
    print(f"  North Q2 2026 net revenue: INR {truth['north_q2_2026_net_revenue']:,.0f}")
    print(f"  North Q3 2026 net revenue: INR {truth['north_q3_2026_net_revenue']:,.0f}")
    print(f"  Drop: {truth['north_drop_pct']:.2f}%")
    print(f"  Orders: {truth['counts']['orders']:,}")
    print(f"  Order items: {truth['counts']['order_items']:,}")

    return truth


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate InsightPilot synthetic dataset")
    parser.add_argument("--db", type=Path, default=DB_PATH, help="Output SQLite path")
    parser.add_argument("--truth", type=Path, default=TRUTH_PATH, help="Output JSON truth path")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="RNG seed")
    parser.add_argument("--scale", type=float, default=DEFAULT_SCALE, help="Scale factor (<1 = smaller)")
    parser.add_argument(
        "--write-truth",
        action="store_true",
        help="Write the computed ground truth to --truth (disabled by default)",
    )
    args = parser.parse_args()
    generate(
        db_path=args.db,
        truth_path=args.truth,
        seed=args.seed,
        scale=args.scale,
        write_truth=args.write_truth,
    )
