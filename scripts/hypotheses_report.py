"""Test hypotheses H1 to H4 on the Olist data and write docs/HYPOTHESES.md (queries, results, effect sizes).

    python scripts/hypotheses_report.py [--db data/olist.db] [--out docs/HYPOTHESES.md]

Base population unless stated: delivered orders with a delivery date, purchased 2017-01 to 2018-08
(order_facts.is_delivered = 1 AND flag_outside_window = 0). Every figure comes from a query or from arithmetic on
query results in this file. These are correlations; nothing here shows cause.
"""

from __future__ import annotations

import argparse
import math
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.report_sql import Check, format_value, open_readonly, render_check, run_check  # noqa: E402

DEFAULT_DB = ROOT / "data" / "olist.db"
DEFAULT_OUT = ROOT / "docs" / "HYPOTHESES.md"
BASE = "is_delivered = 1 AND flag_outside_window = 0"
MIN_SELLER_ORDERS = 30
MIN_STATE_ORDERS = 500
Z_LIMIT = 3.0


def mean_ci(n: int, mean: float, mean_sq: float) -> tuple[float, float]:
    """95% normal-approximation interval for a mean, from n, mean(x) and mean(x^2)."""
    variance = max(mean_sq - mean * mean, 0.0) * n / max(n - 1, 1)
    half = 1.96 * math.sqrt(variance / n)
    return mean - half, mean + half


def diff_ci(a: tuple[int, float, float], b: tuple[int, float, float]) -> tuple[float, float, float]:
    """Difference of means a - b with a 95% interval. Each input is (n, mean, mean of squares)."""
    var_a = max(a[2] - a[1] ** 2, 0.0) * a[0] / max(a[0] - 1, 1)
    var_b = max(b[2] - b[1] ** 2, 0.0) * b[0] / max(b[0] - 1, 1)
    diff = a[1] - b[1]
    half = 1.96 * math.sqrt(var_a / a[0] + var_b / b[0])
    return diff, diff - half, diff + half


def table(headers: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(format_value(value) for value in row) + " |" for row in rows]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- H1


H1_GROUPS = Check(
    "H1a. Review score for late and on-time orders",
    f"SELECT is_late, COUNT(*) AS orders, AVG(review_score) AS avg_score,\n"
    f"       AVG(review_score * review_score) AS avg_score_sq,\n"
    f"       AVG(review_score <= 2) AS low_score_share, AVG(review_score = 5) AS five_star_share\n"
    f"FROM order_facts WHERE {BASE} AND review_score IS NOT NULL\nGROUP BY is_late ORDER BY is_late",
)
H1_BUCKETS = Check(
    "H1b. Review score by days late (negative = early)",
    f"SELECT CASE WHEN days_late <= -15 THEN '1: 15+ days early' WHEN days_late <= -8 THEN '2: 8-14 days early'\n"
    f"            WHEN days_late <= -1 THEN '3: 1-7 days early' WHEN days_late = 0 THEN '4: on the day'\n"
    f"            WHEN days_late <= 3 THEN '5: 1-3 days late' WHEN days_late <= 7 THEN '6: 4-7 days late'\n"
    f"            WHEN days_late <= 14 THEN '7: 8-14 days late' ELSE '8: 15+ days late' END AS bucket,\n"
    f"       COUNT(*) AS orders, ROUND(AVG(review_score), 3) AS avg_score,\n"
    f"       ROUND(100.0 * AVG(review_score <= 2), 2) AS low_score_pct\n"
    f"FROM order_facts WHERE {BASE} AND review_score IS NOT NULL GROUP BY bucket ORDER BY bucket",
)
H1_ROBUST = Check(
    "H1c. Robustness: excluding reviews written before arrival, and excluding orders with timestamp flags",
    f"SELECT 'all' AS subset, is_late, COUNT(*) AS orders, ROUND(AVG(review_score), 3) AS avg_score,\n"
    f"       ROUND(100.0 * AVG(review_score <= 2), 2) AS low_score_pct\n"
    f"FROM order_facts WHERE {BASE} AND review_score IS NOT NULL GROUP BY is_late\nUNION ALL\n"
    f"SELECT 'review after arrival', is_late, COUNT(*), ROUND(AVG(review_score), 3),"
    f" ROUND(100.0 * AVG(review_score <= 2), 2)\n"
    f"FROM order_facts WHERE {BASE} AND review_score IS NOT NULL AND review_before_delivery = 0 GROUP BY is_late\n"
    f"UNION ALL\n"
    f"SELECT 'no timestamp flag', is_late, COUNT(*), ROUND(AVG(review_score), 3),"
    f" ROUND(100.0 * AVG(review_score <= 2), 2)\n"
    f"FROM order_facts WHERE {BASE} AND review_score IS NOT NULL AND flag_timestamp_order = 0 GROUP BY is_late",
)
H1_STRATA = Check(
    "H1d. Confounder check: the gap within the three largest customer states and within single-item orders",
    f"SELECT stratum, is_late, COUNT(*) AS orders, ROUND(AVG(review_score), 3) AS avg_score,\n"
    f"       ROUND(100.0 * AVG(review_score <= 2), 2) AS low_score_pct FROM (\n"
    f"  SELECT 'state ' || customer_state AS stratum, is_late, review_score FROM order_facts\n"
    f"  WHERE {BASE} AND review_score IS NOT NULL AND customer_state IN ('SP', 'RJ', 'MG')\n"
    f"  UNION ALL\n"
    f"  SELECT 'single item', is_late, review_score FROM order_facts\n"
    f"  WHERE {BASE} AND review_score IS NOT NULL AND item_count = 1\n"
    f") GROUP BY stratum, is_late ORDER BY stratum, is_late",
)


def h1_effect(connection: sqlite3.Connection) -> str:
    _, rows = run_check(connection, H1_GROUPS)
    groups = {row[0]: row for row in rows}
    late, on_time = groups[1], groups[0]
    diff, low, high = diff_ci((late[1], late[2], late[3]), (on_time[1], on_time[2], on_time[3]))
    ratio = late[4] / on_time[4]
    return "**Effect size (computed):**\n\n" + table(
        ["measure", "value"],
        [
            ["late orders with a review", late[1]],
            ["on-time orders with a review", on_time[1]],
            ["mean score, late", round(late[2], 3)],
            ["mean score, on time", round(on_time[2], 3)],
            ["difference (late - on time)", round(diff, 3)],
            ["95% CI of the difference", f"{low:.3f} to {high:.3f}"],
            ["share of 1-2 star reviews, late", f"{100 * late[4]:.2f}%"],
            ["share of 1-2 star reviews, on time", f"{100 * on_time[4]:.2f}%"],
            ["ratio of 1-2 star shares", round(ratio, 2)],
        ],
    )


# ---------------------------------------------------------------- H2

H2_STATES = Check(
    f"H2a. Late-delivery rate by customer state (states with at least {MIN_STATE_ORDERS} delivered orders)",
    f"SELECT customer_state, COUNT(*) AS delivered, SUM(is_late) AS late,\n"
    f"       ROUND(100.0 * AVG(is_late), 2) AS late_pct, ROUND(AVG(distance_km), 0) AS avg_distance_km\n"
    f"FROM order_facts WHERE {BASE}\nGROUP BY customer_state HAVING COUNT(*) >= {MIN_STATE_ORDERS}"
    f" ORDER BY late_pct DESC",
)
H2_SELLERS_SQL = f"""
SELECT s.seller_id, COUNT(*) AS delivered, SUM(f.is_late) AS late
FROM order_seller_facts s JOIN order_facts f ON f.order_id = s.order_id
WHERE f.{BASE.replace(" AND ", " AND f.")}
GROUP BY s.seller_id
"""


def h2_states_effect(connection: sqlite3.Connection) -> str:
    _, rows = run_check(connection, H2_STATES)
    overall = connection.execute(f"SELECT COUNT(*), SUM(is_late) FROM order_facts WHERE {BASE}").fetchone()
    rate = overall[1] / overall[0]
    best, worst = rows[-1], rows[0]
    return "**Effect size (computed):**\n\n" + table(
        ["measure", "value"],
        [
            ["delivered orders in base", overall[0]],
            ["overall late rate", f"{100 * rate:.2f}%"],
            [f"states with >= {MIN_STATE_ORDERS} orders", len(rows)],
            ["highest", f"{worst[0]} {worst[3]}% ({worst[1]} orders)"],
            ["lowest", f"{best[0]} {best[3]}% ({best[1]} orders)"],
            ["highest / lowest", round(worst[3] / best[3], 2)],
        ],
    )


def h2_sellers_effect(connection: sqlite3.Connection) -> str:
    rows = connection.execute(H2_SELLERS_SQL).fetchall()
    overall_n = sum(row[1] for row in rows)
    overall_rate = sum(row[2] for row in rows) / overall_n
    eligible = [row for row in rows if row[1] >= MIN_SELLER_ORDERS]
    rates = sorted(row[2] / row[1] for row in eligible)

    def pct(q: float) -> float:
        return 100 * rates[min(len(rates) - 1, int(q * len(rates)))]

    z_high = [
        row
        for row in eligible
        if (row[2] / row[1] - overall_rate) / math.sqrt(overall_rate * (1 - overall_rate) / row[1]) > Z_LIMIT
    ]
    expected_false = len(eligible) * 0.00135  # one-sided normal tail above z = 3
    return (
        f"Seller rows: order and seller pairs in the base ({overall_n:,}); an order with two sellers counts for "
        f"both (D14). Sellers with at least {MIN_SELLER_ORDERS} delivered orders are compared.\n\n"
        "**Effect size (computed):**\n\n"
        + table(
            ["measure", "value"],
            [
                ["sellers with any delivered order", len(rows)],
                [f"sellers with >= {MIN_SELLER_ORDERS} delivered orders", len(eligible)],
                ["overall late rate (order-seller pairs)", f"{100 * overall_rate:.2f}%"],
                ["seller late rate, 10th percentile", f"{pct(0.10):.2f}%"],
                ["seller late rate, median", f"{pct(0.50):.2f}%"],
                ["seller late rate, 90th percentile", f"{pct(0.90):.2f}%"],
                [f"sellers above the overall rate by more than z = {Z_LIMIT:g}", len(z_high)],
                ["expected by chance alone (normal approximation)", round(expected_false, 1)],
            ],
        )
    )


# ---------------------------------------------------------------- H3

H3_SELLER_SQL = f"""
SELECT s.seller_id, COUNT(*) AS delivered, SUM(f.is_late) AS late,
       SUM(f.review_score IS NOT NULL) AS reviewed, SUM(f.review_score <= 2) AS low_reviews
FROM order_seller_facts s JOIN order_facts f ON f.order_id = s.order_id
WHERE f.{BASE.replace(" AND ", " AND f.")}
GROUP BY s.seller_id
"""


def _concentration(rows: list[tuple], value_index: int, label: str) -> list[list[object]]:
    """Share of all `label` held by the top sellers ranked by that count, next to their share of orders."""
    total_value = sum(row[value_index] or 0 for row in rows)
    total_orders = sum(row[1] for row in rows)
    ranked = sorted(rows, key=lambda row: (row[value_index] or 0, row[0]), reverse=True)
    out: list[list[object]] = []
    for share in (0.01, 0.05, 0.10, 0.20):
        top = ranked[: max(1, round(share * len(ranked)))]
        out.append(
            [
                f"top {share:.0%} of sellers by {label}",
                len(top),
                f"{100 * sum(row[value_index] or 0 for row in top) / total_value:.1f}%",
                f"{100 * sum(row[1] for row in top) / total_orders:.1f}%",
            ]
        )
    return out


def _excess(rows: list[tuple], value_index: int, base_index: int, label: str) -> list[object]:
    """Sellers (>= MIN_SELLER_ORDERS) whose rate is over twice the overall rate: their share of label and orders."""
    total_value = sum(row[value_index] or 0 for row in rows)
    total_base = sum(row[base_index] or 0 for row in rows)
    total_orders = sum(row[1] for row in rows)
    rate = total_value / total_base
    flagged = [
        row
        for row in rows
        if row[1] >= MIN_SELLER_ORDERS
        and (row[base_index] or 0)
        and (row[value_index] or 0) / row[base_index] > 2 * rate
    ]
    return [
        f"sellers with >= {MIN_SELLER_ORDERS} orders and a {label} rate over 2x the overall {100 * rate:.2f}%",
        len(flagged),
        f"{100 * sum(row[value_index] or 0 for row in flagged) / total_value:.1f}%",
        f"{100 * sum(row[1] for row in flagged) / total_orders:.1f}%",
    ]


def h3_effect(connection: sqlite3.Connection) -> str:
    rows = connection.execute(H3_SELLER_SQL).fetchall()
    headers = ["group", "sellers", "share of the outcome", "share of orders"]
    late_rows = _concentration(rows, 2, "late orders") + [_excess(rows, 2, 1, "late")]
    low_rows = _concentration(rows, 4, "1-2 star reviews") + [_excess(rows, 4, 3, "1-2 star")]
    return (
        "Ranked by count, the biggest sellers always hold a large share simply because they sell the most, so "
        "each line shows the share of orders next to the share of the outcome. Only a gap between the two means "
        "concentration beyond volume.\n\n**Late deliveries (computed):**\n\n"
        + table(headers, late_rows)
        + "\n**1-2 star reviews (computed):**\n\n"
        + table(headers, low_rows)
    )


H3_DISPATCH = Check(
    "H3b. Where late orders lose time: seller hand-over against the shipping limit, single-seller late orders",
    "SELECT CASE WHEN f.carrier_ts IS NULL THEN 'no carrier date'\n"
    "            WHEN f.carrier_ts > s.shipping_limit_date THEN 'seller handed over after the limit'\n"
    "            ELSE 'seller on time, carrier leg late' END AS where_time_was_lost,\n"
    "       COUNT(*) AS late_orders, ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 2) AS pct\n"
    "FROM order_facts f JOIN order_seller_facts s ON s.order_id = f.order_id\n"
    "WHERE f.is_delivered = 1 AND f.flag_outside_window = 0 AND f.is_late = 1 AND f.seller_count = 1\n"
    "GROUP BY where_time_was_lost ORDER BY late_orders DESC",
    "For comparison, the same split for on-time orders is below.",
)
H3_DISPATCH_ON_TIME = Check(
    "H3c. The same split for on-time single-seller orders",
    "SELECT CASE WHEN f.carrier_ts IS NULL THEN 'no carrier date'\n"
    "            WHEN f.carrier_ts > s.shipping_limit_date THEN 'seller handed over after the limit'\n"
    "            ELSE 'seller on time' END AS seller_hand_over,\n"
    "       COUNT(*) AS on_time_orders, ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 2) AS pct\n"
    "FROM order_facts f JOIN order_seller_facts s ON s.order_id = f.order_id\n"
    "WHERE f.is_delivered = 1 AND f.flag_outside_window = 0 AND f.is_late = 0 AND f.seller_count = 1\n"
    "GROUP BY seller_hand_over ORDER BY on_time_orders DESC",
)

# ---------------------------------------------------------------- H4

H4_DISTANCE = Check(
    "H4a. Late rate and review score by distance quintile (single-seller orders with a distance)",
    "SELECT quintile, COUNT(*) AS orders, ROUND(MIN(distance_km), 0) AS min_km,"
    " ROUND(MAX(distance_km), 0) AS max_km,\n"
    f"       ROUND(100.0 * AVG(is_late), 2) AS late_pct, ROUND(AVG(review_score), 3) AS avg_score,\n"
    f"       ROUND(AVG(delivery_days), 1) AS avg_delivery_days,\n"
    f"       ROUND(AVG(julianday(estimated_date) - julianday(purchase_date)), 1) AS avg_promised_days\n"
    f"FROM (SELECT *, NTILE(5) OVER (ORDER BY distance_km) AS quintile FROM order_facts\n"
    f"      WHERE {BASE} AND distance_km IS NOT NULL)\nGROUP BY quintile ORDER BY quintile",
    "Promised days are from purchase to the estimated date. If the promise grows with distance, distance need not "
    "raise the late rate.",
)
H4_FREIGHT = Check(
    "H4b. Late rate and review score by freight-share quintile",
    f"SELECT quintile, COUNT(*) AS orders, ROUND(MIN(freight_share), 3) AS min_share,"
    f" ROUND(MAX(freight_share), 3) AS max_share,\n"
    f"       ROUND(100.0 * AVG(is_late), 2) AS late_pct, ROUND(AVG(review_score), 3) AS avg_score,\n"
    f"       ROUND(AVG(items_price), 2) AS avg_items_price_brl, ROUND(AVG(distance_km), 0) AS avg_distance_km\n"
    f"FROM (SELECT *, NTILE(5) OVER (ORDER BY freight_share) AS quintile FROM order_facts\n"
    f"      WHERE {BASE} AND freight_share IS NOT NULL)\nGROUP BY quintile ORDER BY quintile",
    "Freight share is high when the items are cheap or far away, so price and distance are shown as confounders.",
)
H4_FREIGHT_WITHIN = Check(
    "H4c. Freight share within distance bands: does it still relate to lateness once distance is held roughly fixed?",
    f"SELECT CASE WHEN distance_km < 200 THEN '1: under 200 km' WHEN distance_km < 800 THEN '2: 200-800 km'\n"
    f"            ELSE '3: 800 km and over' END AS distance_band,\n"
    f"       CASE WHEN freight_share < 0.15 THEN 'a: under 15%' WHEN freight_share < 0.30 THEN 'b: 15-30%'\n"
    f"            ELSE 'c: 30% and over' END AS freight_band,\n"
    f"       COUNT(*) AS orders, ROUND(100.0 * AVG(is_late), 2) AS late_pct, ROUND(AVG(review_score), 3) AS avg_score\n"
    f"FROM order_facts WHERE {BASE} AND distance_km IS NOT NULL AND freight_share IS NOT NULL\n"
    f"GROUP BY distance_band, freight_band ORDER BY distance_band, freight_band",
)


CONTEXT_MONTHLY = Check(
    "C1. Late rate and review score by purchase month",
    f"SELECT purchase_month, COUNT(*) AS delivered, SUM(is_late) AS late, ROUND(100.0 * AVG(is_late), 2) AS late_pct,\n"
    f"       ROUND(AVG(review_score), 3) AS avg_score\nFROM order_facts WHERE {BASE}\n"
    f"GROUP BY purchase_month ORDER BY purchase_month",
    "Not one of H1 to H4: found while checking them. The causes of the spikes have **not** been tested.",
)
CONTEXT_QUARTERLY = Check(
    "C2. Late rate by purchase quarter",
    f"SELECT substr(purchase_month, 1, 4) || '-Q' || ((CAST(substr(purchase_month, 6, 2) AS INTEGER) + 2) / 3)"
    f" AS quarter,\n       COUNT(*) AS delivered, ROUND(100.0 * AVG(is_late), 2) AS late_pct\n"
    f"FROM order_facts WHERE {BASE}\nGROUP BY quarter ORDER BY quarter",
)
CONTEXT_STATES = Check(
    "C3. RJ against MG and SP: seller hand-over against the carrier leg (single-seller orders)",
    "SELECT f.customer_state, COUNT(*) AS delivered, ROUND(100.0 * AVG(f.is_late), 2) AS late_pct,\n"
    "       ROUND(100.0 * AVG(f.carrier_ts > s.shipping_limit_date), 2) AS late_hand_over_pct,\n"
    "       ROUND(AVG(julianday(f.delivered_ts) - julianday(f.carrier_ts)), 1) AS carrier_leg_days,\n"
    "       ROUND(AVG(julianday(f.estimated_date) - julianday(f.purchase_date)), 1) AS promised_days,\n"
    "       ROUND(AVG(f.distance_km), 0) AS avg_distance_km\n"
    "FROM order_facts f JOIN order_seller_facts s ON s.order_id = f.order_id\n"
    "WHERE f.is_delivered = 1 AND f.flag_outside_window = 0 AND f.seller_count = 1\n"
    "  AND f.customer_state IN ('RJ', 'MG', 'SP')\nGROUP BY f.customer_state ORDER BY late_pct DESC",
)


def correlation(connection: sqlite3.Connection, x: str, y: str) -> tuple[int, float]:
    n, sx, sy, sxx, syy, sxy = connection.execute(
        f"SELECT COUNT(*), SUM({x}), SUM({y}), SUM({x} * {x}), SUM({y} * {y}), SUM({x} * {y}) FROM order_facts\n"
        f"WHERE {BASE} AND {x} IS NOT NULL AND {y} IS NOT NULL"
    ).fetchone()
    covariance = sxy / n - (sx / n) * (sy / n)
    deviation = math.sqrt(max(sxx / n - (sx / n) ** 2, 0.0) * max(syy / n - (sy / n) ** 2, 0.0))
    return n, covariance / deviation if deviation else float("nan")


def h4_effect(connection: sqlite3.Connection) -> str:
    rows = []
    for x, y in (
        ("distance_km", "is_late"),
        ("distance_km", "review_score"),
        ("freight_share", "is_late"),
        ("freight_share", "review_score"),
        ("delivery_days", "review_score"),
    ):
        n, r = correlation(connection, x, y)
        rows.append([x, y, n, round(r, 3)])
    return "**Pearson correlation (computed; with a 0/1 outcome this is the point-biserial correlation):**\n\n" + table(
        ["x", "y", "orders", "r"], rows
    )


HEADER = """# Hypothesis tests: Olist delivery and review data

Generated by `python scripts/hypotheses_report.py` from `data/olist.db`. Do not edit by hand: rerun the script.
Verdicts and interpretation are in [FINDINGS.md](FINDINGS.md); definitions are in
[DATA_DECISIONS.md](DATA_DECISIONS.md).

Base population unless stated: delivered orders with a delivery date, purchased 2017-01 to 2018-08.
Late = delivered on a later calendar day than the estimate (D2). Review score = latest review per order (D4).
**These are correlations in observational data. None of them proves a cause.**
"""


def build_report(db_path: Path) -> str:
    connection = open_readonly(db_path)
    try:
        return "\n".join(
            [
                HEADER,
                "## H1. Late deliveries go with lower review scores\n",
                render_check(connection, H1_GROUPS),
                h1_effect(connection),
                render_check(connection, H1_BUCKETS),
                render_check(connection, H1_ROBUST),
                render_check(connection, H1_STRATA),
                "## H2. Late-delivery rates differ a lot by customer state and by seller\n",
                render_check(connection, H2_STATES),
                h2_states_effect(connection),
                "### H2b. Late rate by seller\n",
                h2_sellers_effect(connection),
                "<details><summary>SQL</summary>\n\n```sql\n" + H2_SELLERS_SQL.strip() + "\n```\n\n</details>\n",
                "## H3. A small set of sellers accounts for a large share of late deliveries or low reviews\n",
                "### H3a. Concentration\n",
                h3_effect(connection),
                "<details><summary>SQL</summary>\n\n```sql\n" + H3_SELLER_SQL.strip() + "\n```\n\n</details>\n",
                render_check(connection, H3_DISPATCH),
                render_check(connection, H3_DISPATCH_ON_TIME),
                "## H4. Freight share or distance relates to delays or low reviews\n",
                render_check(connection, H4_DISTANCE),
                render_check(connection, H4_FREIGHT),
                render_check(connection, H4_FREIGHT_WITHIN),
                h4_effect(connection),
                "## Context found along the way (not hypotheses H1 to H4)\n",
                render_check(connection, CONTEXT_MONTHLY),
                render_check(connection, CONTEXT_QUARTERLY),
                render_check(connection, CONTEXT_STATES),
            ]
        )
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
