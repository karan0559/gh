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
python -m pytest -q              # expect 44 passed
ruff check .
ruff format --check .
```

The generated data covers **1 October 2024 through 30 September 2026**.
Generator options: `--db PATH --truth PATH --seed N --scale X` (scale below 1 gives a smaller, faster dataset).
The committed truth file is `data/ground_truth.json`. Generation does not overwrite
it unless `--write-truth` is passed explicitly. Use `--db` and `--truth` for
disposable output paths.

The database helper uses SQLite's five-second connection timeout for lock waits.
Query execution timeouts will be enforced separately by the SQL guard (M3).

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
- **The dataset is synthetic.** No real customer data is used.
- **Free-tier hosting is not durable.** See `docs/PLAN.md` section 5.

## Milestone roadmap

`docs/PLAN.md` holds the deliverables and acceptance criteria. `docs/AUDIT.md` explains why the plan changed.

| # | Milestone | Status |
|---|---|---|
| 1 | Data foundation (generator, ground truth, tests) | ✅ Done |
| M2 | Safe repo and true data, plus a Render deploy test | 🔄 In progress |
| M3 | Tools and knowledge | Next |
| M4 | Agent MVP | Planned |
| M5 | Approval, verifier, failure handling | Planned |
| M6 | Evaluation (32 cases) | Planned |
| M7 | Deploy and package | Planned |
