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
python -m pytest -q              # expect 22 passed (Milestone 1 baseline)
ruff check .
ruff format --check .
```

The generated data covers **1 October 2024 through 30 September 2026**.
Generator options: `--db PATH --truth PATH --seed N --scale X` (scale below 1 gives a smaller, faster dataset).
The committed truth file is `data/ground_truth.json`. Generation does not overwrite
it unless `--write-truth` is passed explicitly. Use `--db` and `--truth` for
disposable output paths.

The database helper uses SQLite's five-second connection timeout for lock waits.
Query execution timeouts are enforced separately by the Milestone 2 SQL guard.

## The planted story (seed 42)

North net revenue fell from **₹18.02 M** (Q2 2026) to **₹15.59 M** (Q3 2026), a drop of **−13.51%**.

| Driver | Description |
|--------|-------------|
| D1 | Stockout of P-17 in North, 3 Aug – 6 Sep 2026 |
| D2 | Campaign C-03 (North, 12% discount) ended 30 Jun 2026 |
| D3 | B2B customer CU-B001 churned after 30 Jun 2026 |
| D4 | Returns spike on P-22 in North, Aug – Sep 2026 (defective batch) |
| Distractor | South dips every Q3 – seasonal, not an anomaly |

## Known limits

- The North drop magnitude is seed-dependent (≈ −4% to −15% across seeds). Tests assert against seed 42.
- `ground_truth.json` does not yet quantify each driver's contribution; Milestone 2's `decompose_change` will produce those numbers.
- The dataset is synthetic; no real customer data is used.

## Milestone roadmap

| # | Milestone | Status |
|---|---|---|
| 1 | Data foundation (generator, ground truth, 22 tests) | ✅ Done |
| 2 | Metric layer, sql_guard, decompose_change, glossary, 30 eval cases | 🔄 Next |
| 3 | LangGraph agent (interpret → plan → execute → reflect → verify → respond) | Planned |
| 4 | Approvals, guardrails, failure handling | Planned |
| 5 | Eval runner, Streamlit UI | Planned |
| 6 | Deploy, report, demo | Planned |
