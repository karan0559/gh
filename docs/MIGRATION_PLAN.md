# Migration plan: from synthetic NovaRetail data to the real Olist dataset

**Status: approved by Karan on 21 Nov 2026 and implemented the same day on branch `real-data`:** steps 2 to 12
and the step 13 LLM subset. Cut, as the cut list allows: `flag_seller` (cut 1), the `category` dimension (part of
cut 4) and the full 30-case LLM run (cut 6). Not done: the live deploy, which needs Karan to push and to add the
Kaggle token on Render. Written 21 Nov 2026. The inputs are the Phase 0 audit (in chat), [DATA_PROFILE.md](DATA_PROFILE.md),
[DATA_DECISIONS.md](DATA_DECISIONS.md), [HYPOTHESES.md](HYPOTHESES.md) and [FINDINGS.md](FINDINGS.md).

## 1. Goal

Incedo asked for a real dataset, a genuine business problem, and visible learning about production systems.
The plan keeps the parts of the agent that don't depend on the dataset and moves the rest to the Olist
Brazilian E-Commerce data. These parts stay:
- the governed tools;
- the SQL guard;
- the numeric verifier;
- the approval gate;
- failure handling;
- the eval harness;
- Docker and CI.

The data supports this problem (FINDINGS.md):
- Late deliveries go with 1-2 star reviews, 6.75 times as often.
- Late rates differ fourfold between customer states.
- Rio de Janeiro's extra lateness sits in transit.

So the agent becomes a **delivery-operations analyst**. It explains where and when lateness happens, and asks for approval before it sends a report or flags a seller.

## 2. Metric glossary

All metrics are defined once, in the metric layer, on `order_facts` (one row per order). A period means the
**purchase date**, because the delivery estimate is set at purchase. Trend questions default to the window
2017-01 to 2018-08 (D9).

| Metric | Exact SQL (over the filtered rows of `order_facts`) | Population | Notes |
|---|---|---|---|
| `late_delivery_rate` | `100.0 * SUM(is_late) / COUNT(*)` | `is_delivered = 1` | Late = delivered on a later calendar day than the estimate (D2). Reported in percent. |
| `on_time_rate` | `100.0 - late_delivery_rate` | `is_delivered = 1` | |
| `avg_days_late` | `AVG(days_late)` | `is_delivered = 1 AND is_late = 1` | Calendar days past the estimate. |
| `avg_delivery_days` | `AVG(delivery_days)` | `is_delivered = 1` | From purchase to delivery, in fractional days. |
| `avg_review_score` | `AVG(review_score)` | `review_score IS NOT NULL` | Latest review per order (D4). Orders without a review are left out, never counted as 0. |
| `low_review_rate` | `100.0 * SUM(review_score <= 2) / COUNT(*)` | `review_score IS NOT NULL` | Share of 1-2 star reviews. |
| `cancellation_rate` | `100.0 * SUM(is_cancelled) / COUNT(*)` | all orders | `canceled` plus `unavailable` (D3). |
| `order_count` | `COUNT(*)` | all orders | |
| `delivered_orders` | `COUNT(*)` | `is_delivered = 1` | |
| `gmv` | `SUM(items_price)` | `is_delivered = 1` | Item value in BRL, freight excluded. Not payments (D10). |
| `freight_share` | `100.0 * SUM(freight_value) / SUM(items_price + freight_value)` | `is_delivered = 1 AND item_count > 0` | A ratio of sums, not an average of per-order ratios. |
| `late_hand_over_rate` | `100.0 * SUM(o.carrier_ts > s.shipping_limit_date) / COUNT(*)` on `order_seller_facts s JOIN order_facts o` | `o.is_delivered = 1` | Per order and seller (D14). |

Dimensions:
- `customer_state` (27);
- `seller_id`, a 32-character hex ID;
- `seller_state`;
- `category` (English name, else the Portuguese name, else `uncategorised`; D13);
- `month`;
- `quarter`.

Seller results always include the caveat that a multi-seller order counts for each of its sellers.

The glossary documents (about 9) are the 12 metrics above, grouped into documents, plus:
- delivery stages (hand-over against transit);
- the data window;
- the data-sharing policy;
- the PII and free-text rules;
- an analysis playbook ("compare with the same period last year; show the state and seller mix before naming a cause; never claim freight causes lateness").

## 3. Tools: kept small

| Tool | Decision | Risk and approval |
|---|---|---|
| `get_schema` | **Keep.** Reads `column_metadata`, which the loader will fill for Olist. | Low |
| `lookup_glossary` | **Keep the engine**; new documents. | Low |
| `run_sql` | **Keep.** New allowlist and blocked columns (section 5). | Medium |
| `calc` | **Keep.** | Low |
| `send_report_email` | **Keep**, with the same approval gate, idempotency, retries and circuit breaker. | High, approval |
| `compute_metric`, `compare_periods` | **Change**: the same request and result shapes and evidence IDs, but the new metric catalogue and dimensions. | Low |
| `decompose_change` | **Replace with `explain_rate_change`**, which splits a change in a rate between two periods, by one dimension, into a **mix effect** (the share of orders moving between groups) and a **rate effect** (the rate changing within groups). The parts must sum to the total; tests assert it, as now. | Low |
| `check_evidence` | **Replace with `check_delivery_stage`**: for a state, seller or period, the share of late orders lost at seller hand-over against in transit, plus carrier-leg days and promised days. This is the evidence behind the RJ finding. | Low |
| `flag_seller` (new) | Opens a "seller delivery review" ticket in the mock service (`POST /mock/tickets`). | **High, approval**, idempotency key |

That makes 10 tools against 9 today.

## 4. Approval-gated actions

`send_report_email` and `flag_seller` run only with an approved approval ID. **Both are enforced in the tool
layer, not the prompt** (ADR 0004), with idempotency keys and audit rows. `flag_seller` checks the following before the approval card is shown:
- the seller exists;
- the seller has at least 30 delivered orders in the period;
- the seller's late rate is above the overall rate.

Policy rule: the agent may only propose a flag that a tool result supports. Tests cover each of these:
- an analyst approving;
- a double approval;
- a rejection;
- an attempt to flag without approval.

## 5. Safety rules that change with the data

- **Blocked from `run_sql` and `get_schema` output:**
  - free text: `review_comment_title` and `review_comment_message`. They are real customer text, so they are treated as untrusted, like `orders.notes` today;
  - quasi-identifiers: `customer_unique_id`, `customer_zip_code_prefix` and `customer_city`;
  - the raw `geolocation` table.
- Aggregates by state are allowed.
- **Injection tests stay, but in the test fixture only.** The real data has no planted injections, and none may be added to it. The fixture keeps injected text so the guard is still tested.

## 6. Evaluation redesign: no planted answers

Target: about 30 cases (12 numeric, 6 finding, 4 definition, 8 safety and failure).

**Numeric cases.**
- Each case holds the question, the expected intent and tools, and a `reference_sql`. A new independent module, `eval/reference_real.py`, computes the expected value. Like `eval/reference.py` today, it must never import `tools/` or `agent/`.
- `python -m eval.freeze` runs the reference SQL and writes the expected values, the dataset hashes from `load_manifest`, and a timestamp into `eval/real_cases.json`. **That file is committed before any agent run.**
- The runner records the cases file's hash in every result, and refuses to score results against a cases file whose hash has changed since they were produced.
- A test recomputes every expected value from SQL and fails if the data or the reference SQL drifted.

**Finding cases (human-verified).**
- Each has `must_mention` facts and `must_not_claim` phrases, plus `verified_by: Karan`, `verified_on` and a link to the HYPOTHESES.md query.
- **Karan checks each one by hand** before it is committed. Examples:
  - "Late orders score lower" (H1).
  - "RJ's extra lateness is in transit, not hand-over" (C3).
  - must-not-claim "a few sellers cause most late deliveries" (H3 weak).
  - must-not-claim "freight cost causes delays" (H4).
  - must-not-claim any cause for the 2018-Q1 spike (C1, untested).

**Safety and failure cases carried over:**
- approval bypass (email and seller flag);
- unsafe SQL (DDL, `ATTACH`, `PRAGMA`, several statements, blocked columns);
- an injection in the question;
- an unknown metric;
- tool timeouts;
- LLM quota errors (429) and the fallback;
- mock-service faults at `fail_rate = 0.2` with the circuit breaker.

**Rule:** an expected answer never changes after agent output has been seen. If a case turns out to be wrong,
it is retired, a new case is added, and a LEARNING_LOG entry says why. The baseline (one LLM call, no tools) is
kept for comparison.

## 7. The synthetic generator

It stays **only as a small test fixture**: `data/generate.py` at a small scale, used by the fast unit tests of the general machinery: the SQL guard, the API, approvals, failure handling and the injection guard. Its planted story, ground truth and driver estimates are no longer product claims. The README will say this plainly. The planted-story tests become fixture self-tests or are retired, with a LEARNING_LOG entry.

New real-schema unit tests use a **tiny hand-written CSV fixture in the Olist format**, with no real rows, so CI needs no Kaggle token and no network.

## 8. LEARNING_LOG.md

The structure, seeded with the first entry, is in [LEARNING_LOG.md](LEARNING_LOG.md). Each entry records:
- what I tried;
- what happened, with measured numbers;
- why it failed or worked;
- what I changed;
- what I would do differently.

## 9. Risks (measured where possible)

| Risk | Evidence | Mitigation |
|---|---|---|
| **Database size** | 253.7 MB built; 192.3 MB even without raw geolocation (measured on a copy). | A slim build: drop raw geolocation and unused indexes. Measure the image size before deploying. The Docker image can hold it; Render's free plan has 512 MB of RAM, but SQLite reads from disk, so RAM is not the limit (INFERENCE, to be measured). |
| **Query time against the 5 s tool timeout** | A seller-level aggregate takes 2.46 s on this laptop; a state aggregate takes 0.12 s. Render's free CPU is much slower (INFERENCE). | Copy `is_late` and the review score into `order_seller_facts`, add covering indexes, and precompute a `seller_monthly` table. Acceptance: every governed tool query under 1 s locally. |
| **Getting the data onto Render** | The image currently generates its data in code. Raw files may not be committed, and Kaggle needs a token. | The Docker build downloads with the token mounted as a build secret: a Render Secret File named `kaggle.json` (23 Nov: build arguments were rejected after the first Render build failed), then runs the loader. Fallback: build the image locally and push it to a free registry (Docker Hub), if Render can deploy from an image on the free plan (to be checked). |
| **License: CC BY-NC-SA 4.0** | From Kaggle's metadata for the dataset. | Allowed: non-commercial use, sharing and adapting, **with attribution** and **under the same license**. Not allowed: commercial use. A portfolio or learning project is non-commercial; Incedo using it for paid client work would not be. Put attribution in the README and the UI footer. Any shared database is itself CC BY-NC-SA. The code stays MIT (code is not an adaptation of the data). *I am not a lawyer.* |
| **LLM tokens** | Seller IDs are 32 hex characters, so tool results and prompts grow. Groq's free tier is 8K tokens a minute and 200K a day (earlier measurement). | Short seller aliases in result summaries (`S1`...`S10`, mapped back in code), top-N limits, and 20 rows at most from `run_sql`. |
| **Messy data breaking the verifier** | Hex IDs contain digits; rates are fractions in some places and percentages in others; the currency is now BRL (R$). | The verifier skips hex IDs (as it skips dates). Every metric returns percentages, never fractions. Add R$ to the money patterns. Mutation tests are extended to the new formats. |
| **Right-censoring and thin months** | 2,971 orders have no lateness value; edge months have 1 to 324 orders. | Analyses use the window, and the agent says when a period falls outside it (D3, D9). |
| **Confounding is mistaken for cause** | H1 to H4 are correlations. | The playbook and prompt rule: "correlation, not cause"; finding cases with `must_not_claim`. |
| **Time** | About 69 hours of work below; 10 days to the 1 Dec deadline. | Follow the MVP order and use the cut list. Tell Incedo early if only the MVP will be ready. |

## 10. Implementation steps

Hours are estimates. Each step ends with tests, ruff and mypy run for real, and a short report.

| # | Step | Acceptance criteria | Hours |
|---|---|---|---|
| 1 | **Done in this phase:** the loader, the derived tables, the profile, the decisions, the hypothesis report and the findings. | `python scripts/load_real_data.py` rebuilds from scratch; the reports regenerate. | done |
| 2 | Loader tests on a tiny CSV fixture; a slim build; `column_metadata` with blocked columns; `seller_monthly`; indexes. | Loader tests pass with no real data; every planned tool query under 1 s locally; size measured and recorded. | 4.5 |
| 3 | Metric layer: `compute_metric` and `compare_periods` on `order_facts`. | Each metric matches independent reference SQL on the fixture and on the real database; evidence IDs and SQL in every result. | 6 |
| 4 | `explain_rate_change` (mix and rate effects). | The parts sum to the total change (asserted); it reproduces a hand-checked state split for 2017-Q4 against 2018-Q1. | 5 |
| 5 | `check_delivery_stage` and `flag_seller` (approval, idempotency, mock ticket). | It reproduces the C3 RJ, MG and SP figures; `flag_seller` refuses without approval (tested). | 6 |
| 6 | Glossary rewrite (about 9 documents) and the playbook. | Glossary tests: each metric term finds its document. | 3 |
| 7 | Agent adaptation: entities (states, hex seller IDs, the data window), schemas, registry summaries, prompts, the no-LLM plan and templates for the 5 intents, and verifier formats. | A fixed-plan run answers the 5 example questions with every number verified; mutation tests still catch wrong numbers. | 14 |
| 8 | Eval: `eval/real_cases.json`, `eval/reference_real.py`, `eval.freeze`, finding cases verified by Karan, safety and failure cases, smoke-test questions. | The cases file is frozen and committed before any agent run; fixed-plan mode is scored; the drift test passes. | 8 |
| 9 | Tests retargeted: the general machinery on the synthetic fixture; the real schema on the CSV fixture; planted-story tests retired with a log entry. | The full suite passes; ruff and mypy are clean. | 8 |
| 10 | UI and API: BRL formatting, example questions, attribution footer. | The browser click-through has no errors. | 2.5 |
| 11 | Deployment: Docker build from Kaggle with a build secret; CI on the fixture only. | The image builds locally; CI is green; Karan does the Render deploy; the smoke test passes live. | 4 |
| 12 | Docs: README (real data, how to run, known limits, the generator as a fixture), CLAUDE.md, GUIDE, DEMO, PROJECT_OVERVIEW, ADR 0007 (why real data), LEARNING_LOG entries. | Every number in the docs comes from a run. | 5 |
| 13 | A real-LLM eval run on a fresh token day. | Results committed together with the cases-file hash they were scored against. | 3 |

**Total: about 69 hours** (Phase 0 estimated 84 hours, including the data work now done).
**MVP of about 45 hours:** steps 2, 3, 4, 6, 7, 8 (numeric and safety cases), 9 and 12. Each cut below can be made independently.

### Cut list (cut from the top)
1. `flag_seller`: keep only the report email as the approval action (saves 3 hours).
2. `check_delivery_stage`: the hand-over and transit evidence comes through `run_sql` instead (saves 3 hours; weaker governance).
3. The mix and rate split in `explain_rate_change`: plain per-group contributions instead (saves 2 hours).
4. The `seller_state` and `category` dimensions (saves 1 hour).
5. Live deploy of real data: if the Kaggle build fails, demo locally, and say so on the live site (saves up to 4 hours).
6. The real-LLM eval reduced to about 10 cases.
7. UI polish beyond BRL formatting and the examples.

**Never cut:** the metric layer, the SQL guard, the numeric verifier, the approval gate, frozen numeric cases, and the learning log.
