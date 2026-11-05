# InsightPilot

Agentic sales-analytics assistant for NovaRetail. Built for the Incedo North Stars pre-joining programme.

## Quick start

```bash
python -m venv .venv
# Windows:   .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
pip install -r requirements.txt
python -m data.generate          # ~5 s; writes data/sales.db, leaves committed truth unchanged
python -m data.generate --write-truth  # explicitly update data/ground_truth.json
python -m pytest -q              # expect 346 passed
ruff check .
ruff format --check .
```

The generated data covers **1 October 2024 through 30 September 2026**.
Generator options: `--db PATH --truth PATH --seed N --scale X` (scale below 1 gives a smaller, faster dataset).
The committed truth file is `data/ground_truth.json`. Generation does not overwrite
it unless `--write-truth` is passed explicitly. Use `--db` and `--truth` for
disposable output paths.

The database helper uses SQLite's five-second connection timeout for lock waits.
Query execution timeouts are enforced separately, by `fetch_with_timeout` in `tools/db.py`.

## Tools (no LLM)

Every tool takes a typed Pydantic request, returns a typed result with an evidence ID, and raises typed errors from `tools/errors.py`.

| Tool | File | Purpose |
|------|------|---------|
| `compute_metric`, `compare_periods` | `tools/metrics.py` | Gross revenue, net revenue, order count, AOV and return rate, by region, category, product, channel, segment or customer |
| `decompose_change` | `tools/decompose.py` | Splits a net-revenue change into gross, discount and refund effects, by dimension, and checks that it reconciles |
| `run_sql` | `tools/sql_guard.py` | Guarded read-only SQL |
| `get_schema` | `tools/schema.py` | Tables and columns, with PII flags |
| `lookup_glossary` | `tools/glossary.py` | Keyword search over `data/glossary/`, using FTS5 with a keyword fallback |
| `calc` | `tools/calc.py` | Arithmetic without `eval` |

`run_sql` has three independent layers: parser checks on one SELECT with allowlisted tables, columns and functions; an SQLite authorizer that refuses the same reads inside the engine; and a read-only connection. Only the re-rendered query runs, never the raw text.

Driver sizes in `data/driver_estimates.json` come from raw SQL in `data/estimate_drivers.py`, which imports nothing from `tools/`, so they can check the tools. To refresh them after changing the generator:

```bash
python -m data.generate --write-truth
python -m data.estimate_drivers --write
```

## The planted story (seed 42)

North net revenue fell from **₹245.14 M** (Q2 2026) to **₹167.63 M** (Q3 2026), a drop of **−31.62%**. Year on year, North's Q3 fell **−10.73%**, while peers moved between −4.33% and +4.17%.

| Driver | Description | Effect on North net revenue (raw SQL estimate) | Share of the drop |
|--------|-------------|------------------------------------------------|-------------------|
| D1 | Stockout of P-26 (Electronics) in North, 3 Aug – 6 Sep 2026 | ₹6.31 M in lost sales | 8.1% |
| D2 | Campaign C-03 (North, 12% discount, +25% orders) ended 30 Jun 2026 | ₹14.73 M Q2 lift lost | 19.0% |
| D3 | B2B customer CU-B001 churned after 30 Jun 2026 | ₹8.22 M | 10.6% |
| D4 | Returns spike on P-16 (Electronics) in North, Aug – Sep 2026 (defective batch) | ₹4.22 M in refunds | 5.5% |
| Distractor | Every region dips in Q3; South is flat year on year | Seasonal, not an anomaly | n/a |

**The drivers explain about 43% of the drop.** The rest is mostly the normal Q3 dip: North also fell 19.12% from Q2 to Q3 in 2025, when nothing was planted.

## Known limits

- **The story is reliable at seed 42 only.** Across 7 other seeds, QoQ stayed between −24.9% and −32.3%, but only 2 kept all four drivers above 5% of the drop, 2 kept North's YoY decline at twice its largest peer's, and only 1 did both. The shipped dataset is fixed at seed 42, and its D4 share (5.5%) and YoY margin are close to the thresholds.
- **Noise can outrank a real driver.** P-21 had nothing planted but shows the largest product fall in North (₹15.19 M), ahead of D4's P-16 (₹13.20 M) and D1's P-26 (₹10.30 M). P-06 also ranks above P-26. A large fall is not a cause by itself, so the agent must check the evidence.
- **Driver figures are estimates that overlap.** They do not add up to an exact bridge. D2 compares Q2 2026 with Q2 2025, so it includes a year of noise; the planted effect is closer to 10% of North's base net revenue.
- **Return rate depends on `--scale`.** The baseline is `0.04 * scale`, so datasets below scale 1.0 have fewer returns than the planted story assumes.
- **Order region is not customer home region.** Most orders are placed outside the customer's home region. "North" always means the order's region.
- **`run_sql` is safe, not necessarily correct.** It stops unsafe queries, but it cannot make hand-written SQL follow the official definitions: a query can still sum `orders.revenue` and call it net, or miss duplicates. Prefer the metric tools. The M5 verifier checks that numbers came from tools, not that the SQL was the right question.
- **`run_sql` refuses some valid SQL.** UNION, recursive CTEs, comments and `SELECT *` on `customers` or `orders` are all refused. Queries must name their columns and be rewritten without those features.
- **Recent return rates are incomplete.** Returns are attributed to the order date, and return dates are capped at the end of the data, so the latest orders have had less time to be returned.
- **The glossary finds words, not meaning.** A synonym that no document contains will not match.
- **NovaRetail's policies and some definitions are invented for this project.** That covers the data-sharing rules, the churn rule, and the choices that AOV uses net revenue and return rate counts order lines. None of them comes from Incedo.
- **The dataset is synthetic.** No real customer data is used.
- **Free-tier hosting is not durable.** See `docs/PLAN.md` section 5.

## Milestone roadmap

`docs/PLAN.md` holds the deliverables and acceptance criteria. `docs/AUDIT.md` explains why the plan changed.

| # | Milestone | Status |
|---|---|---|
| 1 | Data foundation (generator, ground truth, tests) | ✅ Done |
| M2 | Safe repo and true data, plus a Render deploy test | ✅ Done |
| M3 | Tools and knowledge | ✅ Done |
| M4 | Agent MVP | Next |
| M5 | Approval, verifier, failure handling | Planned |
| M6 | Evaluation (32 cases) | Planned |
| M7 | Deploy and package | Planned |
