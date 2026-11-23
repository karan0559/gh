# InsightPilot Milestone 2 Plan

## Purpose

This document records what we are currently preparing to build before implementation
starts. Milestone 2 adds deterministic analytics tools and strengthens the data
foundation. It does not add an LLM or agent graph.

## Current state

- Milestone 1 data generation is complete.
- The generated data period is **1 October 2024 through 30 September 2026**.
- The committed dataset truth is stored in `data/ground_truth.json`.
- PII configuration starts in `data/config.py` under `PII_COLUMNS` and is
  materialized in the SQLite `column_metadata` table.
- There is no `discounts` table. Discount information is stored in:
  - `campaigns.discount_pct`
  - `orders.discount_amount`
  - `order_items.discount_pct`
  - `order_items.line_discount`
- The current baseline test command passes:

```text
python -m pytest -q
22 passed
```

## Goals

### 1. Strengthen the data-foundation tests

Add or improve tests for:

- D1: no P-17 North sales during the stockout window.
- D2: campaign C-03 discounts stop after 30 June 2026 and North order volume
  decreases afterward.
- D3: CU-B001 ordered weekly before 30 June 2026 and stopped afterward.
- D4: P-22 North return rate during August–September 2026, not only return
  presence.
- Foreign-key integrity.
- Order totals matching sums of their order items.
- South seasonal dips in both 2025 and 2026, with approximately flat
  year-over-year results.
- Tolerances for seed-derived numbers instead of brittle exact comparisons.

### 2. Make dataset generation safe

Change the generator so that:

- `python -m data.generate` creates the database but does not overwrite the
  committed `data/ground_truth.json`.
- Updating the committed truth file requires an explicit flag, such as
  `--write-truth`.
- Tests can continue to write temporary truth files in temporary directories.

### 3. Update CI and dependency pins

- Add Python 3.13 to the GitHub Actions matrix.
- Keep `pytest==9.1.1`.
- Keep `ruff==0.17.1`.
- Install and pin the exact resolved `sqlglot` version.
- Ensure CI generation writes only to disposable output paths.

### 4. Build deterministic Milestone 2 tools

No LLM calls are used in this milestone.

#### Read-only database helper

Create `tools/db.py` with:

- SQLite `mode=ro` connections.
- Explicit failure for write attempts.
- Small typed helpers for executing read-only queries.

#### Metric layer

Create `tools/metrics.py` with:

- `compute_metric`.
- `compare_periods`.
- Typed Pydantic result models.
- Evidence IDs and exact SQL or parameters in every result.
- Gross revenue, net revenue, order count, AOV, and return rate.
- Grouping by region, category, product, channel, and customer segment.
- Official net-revenue logic implemented once:
  - completed orders only;
  - duplicate `order_ref` values de-duplicated by lowest `order_id`;
  - gross revenue minus discounts minus refunds;
  - refunds attributed to the original order date;
  - NULL regions reported as `unassigned`.

Prefer SQL group sums over pandas unless pandas is clearly required.

#### SQL guard

Create `tools/sql_guard.py` with:

- `sqlglot` parsing.
- Exactly one read-only `SELECT`.
- Table and column allowlists.
- PII blocking using `column_metadata`.
- Rejection of writes, multi-statements, comments used to smuggle statements,
  `ATTACH`, and `PRAGMA`.
- Automatic row limits.
- Query timeout enforcement.

#### Change decomposition

Create `tools/decompose.py` with:

- Product, channel, customer-segment, and campaign contribution analysis.
- Volume, price, and mix effects where they can be defined reliably.
- A reconciliation assertion proving contributions sum to the total change.
- Driver contribution values added to the committed truth or a documented
  companion file.

#### Glossary

Add `data/glossary/` documents and `tools/glossary.py` for:

- Net revenue.
- Gross revenue.
- AOV.
- Return rate.
- Churn.
- Fiscal calendar.
- Region mapping.
- Data-sharing policy.
- PII rules.
- Duplicate-order handling.

Index the documents with SQLite FTS5. If FTS5 is unavailable, provide and
document a simple keyword-scoring fallback.

### 5. Add the first evaluation cases

Add 30 cases under `eval/cases/`.

Each case should include:

- The business question.
- Expected intent.
- Expected tools.
- Expected key numbers.
- Whether approval is required.

Expected numeric values must be calculated with independent raw SQL and then
checked against the corresponding tool result. The tool under test must never
generate its own expected answer.

Include adversarial cases for:

- SQL injection through `run_sql`.
- Multi-statement SQL.
- PII requests.
- Unknown metrics.
- Unsupported tables and columns.

## Proposed implementation order

1. Correct documentation and dependency/CI discrepancies.
2. Strengthen the generator CLI and data-foundation tests.
3. Add the read-only database helper.
4. Add the metric layer and its tests.
5. Add `sql_guard` and adversarial tests.
6. Add `decompose_change` and reconciliation tests.
7. Add glossary documents, indexing, fallback behavior, and tests.
8. Add the 30 eval cases with independent raw-SQL expectations.
9. Run the complete Milestone 2 validation suite and update project progress.

## Validation gate

The milestone is complete only after these commands are run successfully:

```powershell
python -m pytest -q
ruff check .
ruff format --check .
```

Additional checks:

- Default generation leaves `data/ground_truth.json` unchanged.
- The explicit truth-writing flag updates truth output when requested.
- The read-only database rejects writes.
- Foreign keys and order totals are valid.
- Decomposition contributions reconcile to the period change.
- SQL guard blocks all specified adversarial inputs.
- Glossary lookup works through FTS5 or its documented fallback.
- Evaluation expectations come from independent raw SQL.

## Known limitations to document

- Seed-derived volumes, rates, and revenue figures require tolerances.
- The synthetic dataset is fixed at seed 42 for the committed truth.
- Driver decomposition may require an explicit residual or unexplained bucket.
- FTS5 availability depends on the SQLite build.
- Milestone 2 remains deterministic and does not yet include the LLM agent,
  approvals, UI, or deployment.

## Approval point

This is the proposed plan. Implementation should begin only after approval.
