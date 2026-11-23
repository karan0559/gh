# InsightPilot — Complete Project Status & Progress Report

**Project:** Incedo North Stars Pre-Joining Programme — AI Mini-Project  
**Repository:** `Incedo_mini_project`  
**Current State:** Milestone 1 Complete & Verified | Pre-Milestone 2 Alignment Complete | Ready for Milestone 2  
**Date:** 20 October 2026  

---

## 1. Executive Summary

InsightPilot is an agentic sales-analytics assistant for **NovaRetail**, designed to answer complex business questions (e.g., *"Why did North region sales drop in Q3 2026?"*) by combining deterministic SQL/metric tools, business glossary lookups, and LLM reasoning with rigorous evaluation and guardrails.

All foundation work (Milestone 1), bug fixes, architectural alignments, and pre-Milestone 2 design decisions have been implemented and verified:
- **Pytest Suite:** 22/22 tests passing cleanly in ~16s (with dynamic in-memory/temp database generation).
- **Code Quality:** `ruff check .` clean (0 errors), `ruff format --check .` clean (8 files formatted).
- **Ground Truth:** Single committed source of truth (`data/ground_truth.json`) with planted driver definitions and exact dataset numbers.
- **Independence:** Test fixtures decoupled from local database files via `tests/conftest.py`.

---

## 2. Detailed Log of Completed Work

### 2.1 Milestone 1: Data Foundation & Synthetic World
We inspected and established the deterministic synthetic world generator that models retail operations from 1 October 2024 through 30 September 2026 across 4 regions, 30 products, and 610 customers.

* **SQLite Schema (`data/schema.sql`)**:
  * 10 relational tables: `regions`, `channels`, `campaigns`, `customers`, `products`, `orders`, `order_items`, `returns`, `inventory_weekly`, `column_metadata`.
  * Comprehensive indexing on dates, product IDs, customer IDs, and region IDs.
* **Deterministic Generator (`data/generate.py`)**:
  * Four independent seeded RNG streams (`rng_orders`, `rng_items`, `rng_inventory`, `rng_returns`) ensuring stable cross-table distributions.
  * Plants 4 distinct drivers explaining the North Q3 2026 net revenue dip:
    * **D1 (Stockout):** Product `P-17` in North has 0 inventory for 5 consecutive weeks (3 Aug – 6 Sep 2026).
    * **D2 (Campaign End):** Campaign `C-03` (12% discount in North) concluded on 30 June 2026.
    * **D3 (Customer Churn):** High-volume B2B customer `CU-B001` ceased ordering after 30 June 2026.
    * **D4 (Quality / Defective Returns):** Product `P-22` experienced a defective batch with ~35% return rate in North (Aug–Sep 2026).
  * Plants 1 seasonal distractor (South dip in Q3 every year — normal seasonality).
  * Plants 3 realistic dirty-data edge cases:
    * 60 duplicate order reference pairs (120 total rows).
    * 40 orders with `NULL` region.
    * 5 orders with prompt-injection text embedded in `notes` (testing LLM security).

### 2.2 Initial Environment Setup & Bug Fixes
* **Resolved SQL Alias Mismatch**: Fixed a runtime error in `generate.py` where a CTE query filtered by `o.region_id` on an unaliased `orders` table (`AND region_id = ?`).
* **Fixed Windows Console Encoding Crash**: Resolved `UnicodeEncodeError` when printing the Indian Rupee symbol (`₹`) on Windows (cp1252 codepage) by switching to `INR`.
* **Cleaned Lint Warnings**: Removed unused variables (`product_map`, `b2b_cust`) and unused imports, and aligned module import sorting according to PEP 8 / Ruff.

### 2.3 Pre-Milestone 2 Alignment: 9 Key Decisions Executed

| # | Topic | Action Taken | Current Status |
|---|-------|--------------|----------------|
| **1** | **Dataset Numbers & GT Truth** | Removed hardcoded numbers from `CLAUDE.md` and `data/config.py`. Made `data/ground_truth.json` the single source of truth. | ✅ Done |
| **2** | **Duplicate Orders Definition** | Clarified `NUM_DUPLICATE_ORDERS = 60`: 60 duplicate rows planted, yielding 60 distinct refs that appear twice (120 rows total). Updated generator, tests, and documentation. | ✅ Done |
| **3** | **Isolated Test Fixtures** | Built `tests/conftest.py` with session fixture `db_conn` that builds a fresh SQLite database in a temporary directory. CI configured to generate at `scale=1.0`. | ✅ Done |
| **4** | **Roadmap Verification** | Audited roadmap in `CLAUDE.md` confirming 6 core milestones. Updated Sections 3 and 5 with committed truth documentation. | ✅ Done |
| **5** | **Driver Metadata in GT** | Extended `data/ground_truth.json` to include structured `planted_drivers` metadata (IDs, types, products/customers, dates, and evidence signatures). Added test coverage. | ✅ Done |
| **6** | **Dependency Separation** | Created `requirements.txt` (`pydantic>=2.0`, `sqlglot==30.23.0`, `pandas>=2.0`). Maintained dev tools in `requirements-dev.txt` (`pytest==9.1.1`, `ruff==0.17.1`). | ✅ Done |
| **7** | **SQLite FTS5 Verification** | Tested and verified SQLite FTS5 virtual table support in standard CPython Windows environment. Decided on a separate `data/glossary.db` to keep `sales.db` read-only. | ✅ Done |
| **8** | **Decomposition Method** | Established decomposition mathematical formula: exact group-level difference calculation with explicit "unexplained" residual and a 0.01 INR sum verification. | ✅ Ready to code |
| **9** | **Safe Calculator (`calc`)** | Specified safe AST-based mathematical evaluation tool (`tools/calc.py`) to prevent LLM arithmetic hallucination. | ✅ Ready to code |

---

## 3. Current Project Structure

```
c:\Incedo_mini_project\
├── .github/
│   └── workflows/
│       └── ci.yml               # GitHub Actions CI matrix (Py 3.11, 3.12, 3.13: ruff, generate, pytest)
├── .gitignore                   # Ignores .venv, caches, sales.db (ground_truth.json committed)
├── .env.example                 # Environment configuration template
├── CLAUDE.md                    # System specification & milestone roadmap
├── README.md                    # Project documentation & user setup guide
├── pyproject.toml               # Pytest (pythonpath=".", testpaths="tests") & Ruff configuration
├── requirements.txt             # Runtime dependencies: pydantic>=2.0, sqlglot==30.23.0, pandas>=2.0
├── requirements-dev.txt         # Dev dependencies: pytest==9.1.1, ruff==0.17.1
├── data/
│   ├── __init__.py
│   ├── config.py                # World constants, seeds, planted driver definitions, tolerances
│   ├── schema.sql               # SQLite DDL (10 tables, indexes)
│   ├── generate.py              # CLI & data generation engine (~900 lines)
│   ├── sales.db                 # Local generated database (~18 MB, gitignored)
│   └── ground_truth.json        # Single source of truth (committed)
├── tests/
│   ├── __init__.py
│   ├── conftest.py              # Session fixture: builds fresh isolated DB in tmp
│   └── test_data_generation.py  # 22 automated tests validating schema, numbers, and drivers
└── PROJECT_PROGRESS.md          # Comprehensive progress tracking document (this file)
```

---

## 4. Current Test & Quality Verification

### 4.1 Pytest Results
```text
$ .venv\Scripts\python -m pytest -v
============================= test session starts =============================
platform win32 -- Python 3.13.2, pytest-9.1.1, pluggy-1.7.0
rootdir: C:\Incedo_mini_project
configfile: pyproject.toml
testpaths: tests
collected 22 items

tests/test_data_generation.py::test_required_tables_exist PASSED         [  4%]
tests/test_data_generation.py::test_region_count PASSED                  [  9%]
tests/test_data_generation.py::test_campaign_count PASSED                [ 13%]
tests/test_data_generation.py::test_order_count PASSED                   [ 18%]
tests/test_data_generation.py::test_order_items_count PASSED             [ 22%]
tests/test_data_generation.py::test_returns_count PASSED                 [ 27%]
tests/test_data_generation.py::test_inventory_count PASSED               [ 31%]
tests/test_data_generation.py::test_customer_count PASSED                [ 36%]
tests/test_data_generation.py::test_product_count PASSED                 [ 40%]
tests/test_data_generation.py::test_north_q2_2026_net_revenue PASSED     [ 45%]
tests/test_data_generation.py::test_north_q3_2026_net_revenue PASSED     [ 50%]
tests/test_data_generation.py::test_north_drop_is_negative_and_significant PASSED [ 54%]
tests/test_data_generation.py::test_d1_stockout_zero_weeks PASSED        [ 59%]
tests/test_data_generation.py::test_d3_churned_customer_no_q3_orders PASSED [ 63%]
tests/test_data_generation.py::test_d4_defective_returns_present PASSED  [ 68%]
tests/test_data_generation.py::test_south_distractor_q3_dip PASSED       [ 72%]
tests/test_data_generation.py::test_edge_duplicate_orders PASSED         [ 77%]
tests/test_data_generation.py::test_edge_null_region_orders PASSED       [ 81%]
tests/test_data_generation.py::test_edge_injection_notes PASSED          [ 86%]
tests/test_data_generation.py::test_determinism_same_seed PASSED         [ 90%]
tests/test_data_generation.py::test_ground_truth_has_planted_drivers PASSED [ 95%]
tests/test_data_generation.py::test_ground_truth_tolerances_present PASSED [100%]

============================= 22 passed in 16.13s =============================
```

### 4.2 Linter & Formatter Status
```text
$ .venv\Scripts\ruff check .
All checks passed!

$ .venv\Scripts\ruff format --check .
8 files already formatted
```

---

## 5. Next Phase: Milestone 2 Plan (Deterministic Tools)

Milestone 2 builds the deterministic tool layer required by the LLM agent. **No LLM calls or paid APIs are used in this milestone.**

### Planned Deliverables
1. **`tools/db.py`**: Safe, read-only SQLite connection manager with URI mode `file:... ?mode=ro` and statement query helpers.
2. **`tools/metrics.py`**: Metric calculation engine (`compute_metric`, `compare_periods`) with Pydantic v2 schemas (`MetricResult`, `MetricComparison`) and evidence attribution IDs.
3. **`tools/sql_guard.py`**: SQL parser using `sqlglot` that enforces:
   - Read-only queries (disallowing `INSERT`, `UPDATE`, `DELETE`, `DROP`, `ATTACH`, `PRAGMA`).
   - Table allowlisting.
   - Limit enforcement and query cost guards.
4. **`tools/decompose.py`**: Multidimensional root-cause decomposition (`decompose_change`) breaking revenue changes down by product, channel, customer segment, and campaign.
5. **`tools/calc.py`**: AST-based calculator evaluating arithmetic expressions safely.
6. **`data/glossary/` & `tools/glossary.py`**:
   - 10 markdown glossary files covering business terms (Net vs Gross Revenue, AOV, Churn, Return Rate, PII rules, etc.).
   - FTS5 virtual table indexer in `data/glossary.db` and BM25 search function `lookup_glossary(query)`.
7. **`eval/cases/`**: 30 deterministic test cases in JSON format (10 KPI lookups, 8 root cause, 5 glossary, 7 adversarial).
8. **Unit Tests**: Test suite for all tools (`tests/test_metrics.py`, `tests/test_sql_guard.py`, `tests/test_decompose.py`, `tests/test_glossary.py`, `tests/test_calc.py`).

---

## 6. How to Reproduce and Verify

```bash
# 1. Activate environment
.venv\Scripts\activate

# 2. Install dependencies
pip install -r requirements.txt
pip install -r requirements-dev.txt

# 3. Generate dataset and ground truth
python -m data.generate

# 4. Run tests
python -m pytest -v

# 5. Lint and format checks
ruff check .
ruff format --check .
```
