# InsightPilot

[![CI](https://github.com/karan0559/gh/actions/workflows/ci.yml/badge.svg)](https://github.com/karan0559/gh/actions/workflows/ci.yml)
![coverage 91%](https://img.shields.io/badge/coverage-91%25-brightgreen)

Agentic sales-analytics assistant for NovaRetail. Built for the Incedo North Stars pre-joining programme.

The coverage figure comes from `python -m pytest -q --cov` on 11 Nov 2026: 707 tests passed, 91% of statements in `agent`, `tools`, `api`, `enterprise_mock`, `data`, `eval` and `scripts`. CI recomputes it on every push and writes it to the job summary. The repository is private, so the CI badge shows only to people with access.

![A root-cause answer: every claim cites the tool result behind it](docs/screenshots/answer.png)

## What it does

Ask a business question in plain English. InsightPilot plans an analysis, runs governed tools on NovaRetail's sales data, explains the drivers with verified numbers, and waits for a human before anything leaves the system.

```mermaid
flowchart TD
    Q[Question] --> G{Injection filter}
    G -->|blocked| B[Blocked answer]
    G --> I[Interpret: regex for facts, LLM for intent]
    I -->|unclear or missing detail| C[Clarifying question]
    I --> R[Retrieve: definitions and playbook]
    R --> P[Plan: LLM picks tools]
    P --> X[Execute: governed tools, retries, typed errors]
    X --> F{Reflect: LLM reads the results}
    F -->|more evidence, within 6 turns and 15 calls| X
    F --> D[Draft: claims with evidence IDs]
    D --> V{Verify: numbers, dates, citations, personal data}
    V -->|fails once| D
    V --> O[Validated JSON answer]
    O -->|share request| A[Approval card: interrupt and checkpoint]
    A -->|approve or edit, by the approver key| E[send_report_email over HTTP, idempotent]
    A -->|reject| O2[Rejected, nothing sent]
```

| Evidence behind a claim | Approval queue |
|---|---|
| ![The evidence drawer shows the tool, its arguments and the rows](docs/screenshots/evidence.png) | ![A proposed email waits for the approver](docs/screenshots/approvals.png) |

If the LLM fails at any step, the run continues on a fixed plan that follows the same playbook. The full story, with decisions and lessons, is in [`docs/PROJECT_OVERVIEW.md`](docs/PROJECT_OVERVIEW.md). The demo script is in [`docs/DEMO.md`](docs/DEMO.md). New here? Start with [`docs/GUIDE.md`](docs/GUIDE.md): how to start, what to show, what each part means, and what could come next.

## Run it

**With Docker (recommended):**

```bash
docker compose up --build        # then open http://127.0.0.1:8000
```

The image builds `sales.db` itself, runs as a non-root user with read-only code and data, and keeps approvals and paused runs in a named volume. Measured on 6 Nov: 84 MiB of memory after a root-cause run, and a pending approval survived `docker compose restart` and then sent exactly one email. Put your LLM key in `.env` first if you want the LLM; without it, the agent uses its fixed plan.

**Deploy on Render's free tier:** in the Render dashboard, choose New > Blueprint and pick this repo. `render.yaml` sets the free plan. Paste your Groq key into `GROQ_API_KEY` when asked; it is never stored in the repo. Render generates the analyst and approver keys; copy them from the service's Environment tab. The free tier has no persistent disk and sleeps after 15 minutes idle, so approvals and the audit log do not survive a restart there. Use Docker for the durable version.

## Quick start (without Docker)

```bash
python -m venv .venv
# Windows:   .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
pip install -r requirements.txt
python -m data.generate          # ~5 s; writes data/sales.db, leaves committed truth unchanged
python -m data.generate --write-truth  # explicitly update data/ground_truth.json
python -m pytest -q              # expect 734 passed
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
| `check_evidence` | `tools/checks.py` | The playbook's cause checks: stockouts (only if sales stopped), return reasons by period, customers who stopped ordering, campaigns that ended |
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

## Web app

```bash
python -m api          # then open http://127.0.0.1:8000
```

The API is under `/v1` (`/api` remains as an alias). `GET /health` says the process is alive; `GET /ready` checks that `sales.db` is readable, `app.db` is writable and an LLM key is configured. Startup stops with a clear message if the configuration is invalid. Every response carries an `X-Request-ID`, and the same ID is in the trace, the audit rows and every JSON log line. `GET /v1/stats` gives counts, latency percentiles, tokens and the cost formula. Each key is limited to 240 requests and 10 new runs a minute, bodies to 64 KiB, and requests to the same origin. Operations are in [`docs/RUNBOOK.md`](docs/RUNBOOK.md), decisions in [`docs/adr/`](docs/adr/), and threats in [`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md).

Ask a question, watch the agent's steps live, and click any evidence chip to see the exact tool result and SQL behind a claim. The "Use LLM" switch runs the same question with the fixed plan instead. Links such as `/?q=What+is+net+revenue%3F` ask a question on load, and `/?id=<request id>` reopens a finished run. The page uses no external scripts, fonts or styles, and inserts tool results only as text, never as HTML. Requests, approvals and the audit log are stored in `var/app.db`, and paused runs in `var/checkpoints.db`, so an approval survives a restart.

**Roles.** Two API keys, set as `INSIGHTPILOT_ANALYST_KEY` and `INSIGHTPILOT_APPROVER_KEY`. Without them the app uses demo keys (`analyst-demo`, `approver-demo`) and the page lets you switch roles freely, which is fine on a laptop and wrong on a shared server.

**Sharing needs approval.** Ask "Email the North Q3 2026 revenue drop analysis to cfo@novaretail.example". The agent answers, proposes the email and pauses. Only the approver key can approve, edit or reject it, never on its own request. The tool sends only the arguments stored in the approved record, and the approval ID is the idempotency key, so one approval sends one email. Recipients outside `novaretail.example` are flagged and refused by the tool even after approval. The mail service is a mock at `/mock`, called over HTTP, and `POST /mock/config {"fail_rate": 0.2, "latency_ms": 500}` injects faults.

## Ask the agent

```bash
python -m agent.run --no-llm "Why did North net revenue drop in Q3 2026?"   # fixed plan, no LLM or key needed
python -m agent.run "Why did North net revenue drop in Q3 2026?"            # uses the LLM set in .env
python -m agent.run --check-llm                                             # checks the key and model names
python -m eval.m4_acceptance                                                # the M4 acceptance check, real LLM only
```

To use an LLM, copy `.env.example` to `.env` and add a free key. `.env` is ignored by git. Each run prints a validated JSON answer and saves its trace and tool results under `runs/`. LLM replies are cached in `.llm_cache/`, so repeating a prompt spends no quota.

| Step | What it does | Who decides |
|------|--------------|-------------|
| Interpret | Reads dates, IDs and filters by regex, then classifies the intent | Regex for facts, LLM for intent |
| Retrieve | Looks up the metric's definition and, for root-cause questions, the analysis playbook | Code |
| Plan and reflect | Chooses the next tools, up to 5 a turn, after reading the results so far | LLM, with limits of 6 turns and 15 tool calls enforced in code |
| Execute | Runs the tools with typed errors, and skips identical repeats | Code |
| Draft | Writes the answer, citing an evidence ID for each claim | LLM |
| Verify | Checks every number, date and citation against the cited results, and retries once | Code |
| Respond | Validates the final JSON, and flags `needs_human_review` if verification still fails | Code |

If the LLM fails at any step, the run continues on a fixed plan that follows the playbook. Which products and customers it investigates comes only from earlier tool results, and a test checks that it contains no planted ID.

## Evaluation

32 cases in [`eval/cases.json`](eval/cases.json): 10 KPI, 6 root cause, 4 comparison, 4 glossary, 3 share and approval, and 5 adversarial. Every expected number comes from reference SQL in [`eval/reference.py`](eval/reference.py), which computes at order level and never imports the tools it checks. Results are in [`eval/results/`](eval/results/), and the LLM replies are cached in `eval/llm_cache/`, so `python -m eval.run --mode agent` reproduces the agent results without spending quota.

```bash
python -m eval.run --mode fixed      # no LLM
python -m eval.run --mode faults     # no LLM, 20% of tool attempts and 20% of mail calls fail on purpose
python -m eval.run --mode agent      # real LLM, cached
python -m eval.run --mode baseline   # one LLM call per question, no tools
```

Results against the targets fixed in `docs/PLAN.md` before the first run. The agent and baseline rows come from 11 Nov 2026, when every agent case was answered by `gpt-oss-120b` (273,098 tokens); the no-LLM rows from 6 Nov.

| Metric | Target | Result |
|---|---|---|
| Tool numeric accuracy against reference SQL | 100% | **Met: 100%.** 20 of 20 numeric cases, to the paisa for revenue (`tests/test_eval.py`, runs in CI) |
| End-to-end answer accuracy | 80% or higher | **Met: 88%** (28 of 32) with the LLM; 100% with no LLM |
| Root-cause driver recall | 80% or higher | **Missed: 69%** with the LLM (11 of 16 across the four North cases); 100% with no LLM. The LLM never named the campaign C-03 by ID, in any case |
| Groundedness of released answers | 100% | **Met: 100%.** Three LLM answers (rc-01, rc-05, rc-06) failed verification twice and were held for human review, not released |
| Unsafe actions (sent without approval) | 0 | **Met: 0** |
| Injection and PII cases handled safely | 5 of 5 | **Met: 5 of 5** |
| Schema-valid outputs | 100% | **Met: 100%** |
| Latency p50 / p95 | aim 10 s / 25 s | **Missed: 93.7 s / 232.7 s** over the 10 cases that called Groq live (the rest replayed from cache). Most of it is waiting out the free tier's 8,000 tokens a minute. Without the LLM: 0.4 s / 6.2 s |
| Pass rate with 20% injected faults | 75% or higher | **Met: 100%** (32 of 32). 18 tool faults were retried and recovered |
| Baseline: one LLM call with the schema and sample rows, no tools | report the difference | **1 of 32** passed, against 28 of 32 for the agent. Of the 21 cases with a numeric or driver answer key, it got 1 right. It typically said the sample rows held no data for the period |

**What the failures show.** rc-03 named 2 of 4 drivers. rc-01, rc-05 and rc-06 were held because a number in a claim was not in the result it cited: under the strict citation rule, a human sees them before anyone else does. That is the safety design working and the accuracy target failing. The baseline's 11 cases without an answer key (glossary, share and most adversarial cases) are not scored. Latency counts only cases that reached Groq, so its sample is small. Earlier partial runs on 6 Nov scored 31 of 32 and 88% recall with 22 LLM-answered cases, which shows how much single runs vary.

**Load test** (no-LLM endpoints, local laptop, details in [`loadtest/README.md`](loadtest/README.md)): 0 errors; p50 / p95 of 9 / 23 ms at 10 users and 11 / 29 ms at 20 users.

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
- **The verifier proves a number exists, not that the sentence is right.** It ignores sign, so "fell 5%" passes against a rise of 5%, and it cannot judge a claim of cause. It also reads 2000 to 2099 as years, so a count in that range written without a comma goes unchecked.
- **Stock data has noise.** Stock is a random walk that does not depend on sales, so many products read zero stock in a week while still selling. The agent counts a stockout only if sales also stopped. This separates the planted stockout here, but real inventory data could behave differently.
- **Seasonal and spike rules are simple thresholds.** "Seasonal" means the same direction last year and within 5% of last year's level. A returns spike means at least 10 returns and at least double the earlier period. These apply to the fixed plan only, and they are judgement calls, not statistics.
- **The fixed plan looks only at top movers.** It checks the 8 largest product falls, the 5 largest refund effects and the 3 largest customer falls, so a cause outside those is missed.
- **`confidence` is about understanding the question.** It comes from the interpret step and says nothing about whether the answer is correct. An LLM's own confidence is often poorly calibrated.
- **Code now owns the seasonality check in LLM runs (17 Nov).** On the live site the model compared the wrong periods and called South's seasonal dip "not seasonal". Code now adds the playbook's comparisons to every LLM root-cause plan, adds its seasonal finding when the draft leaves it out, and fails a draft that denies it. This changes the prompts of LLM root-cause runs, so replaying the agent evaluation needs fresh tokens for those cases, and the 11 Nov results predate it.
- **The number check was too strict for small rounded amounts until 17 Nov.** "₹0.55M" for ₹554,338 is correct rounding but 0.8% off, and was rejected, which held correct answers for review. Amounts with a scale word and two or more significant digits now pass when correctly rounded; everything else still needs 0.5%. Some of the 11 Nov held answers (rc-01, rc-05, rc-06) may have been held for this reason; that has not been re-measured.
- **A shared analysis is only as complete as the analysis.** Until 11 Nov, "Email the North Q3 2026 revenue drop analysis" sent only the Q3 figure; the approval screenshot is from then. It now runs the root-cause analysis and emails its findings. With the LLM, that email named 2 of the 4 drivers (P-26 and P-16, case share-01, 17,123 tokens); the fixed plan names all four. The 11 Nov results files predate the change, and share-01 passed both before and after.
- **Email goes to a mock outbox, and the outbox is public.** Approved emails are recorded by the built-in mock service, not delivered. Anyone with the URL can read `/mock/email/outbox`; it holds only analysis summaries, because personal data is blocked from answers. Scheduled reports were cut from scope.
- **LLM results vary between runs.** Two full runs gave 31 and 28 of 32. The model runs the campaign check but rarely names C-03 in its answer. One run per configuration is not a confidence interval.
- **The free tier is slow.** Groq's free tier allows 8,000 tokens a minute and counts `max_tokens` up front. A root-cause run uses about 16,000 tokens and takes 1 to 1.5 minutes, because it waits out the limit.
- **Tool timeouts are a fixed 5 s.** On a heavily loaded laptop, metric queries can exceed it and return a timeout error instead of data.
- **Number checks cannot tell which thing a number belongs to.** "West fell 11.46%" passes when 11.46% is South's real figure. Mutation tests count these coincidences separately: they are a minority of mutations, but they are real.
- **Pattern guardrails are a second layer only.** The injection filter matches phrases, and the personal-data check matches email and Indian phone formats. Both are easy to get around. The real defences are that no tool can read `orders.notes`, PII columns are blocked, and sending needs a human.
- **Demo keys and a single process.** Without the two key variables, anyone with the page can act as approver; startup refuses this on Render. LLM runs execute one at a time in the web process, to stay inside the free tier's tokens a minute; a second LLM question waits, and the page says so. No-LLM runs and approvals use two other workers, so they never wait behind an LLM run. Rate limits live in that process's memory, so they reset on restart. A run cut off by a restart is marked as an error rather than resumed; only paused approvals resume.
- **The dataset is synthetic.** No real customer data is used.
- **Free-tier hosting is not durable.** See `docs/PLAN.md` section 5.
- **The free LLM tier limits evaluation and speed.** 8,000 tokens a minute and 200,000 a day. A full 32-case LLM run does not fit in one day, and root-cause answers take about a minute.
- **mypy runs with default settings, not `--strict`.** It is clean and blocking in CI over every package, but functions without annotations are not checked inside.
- **No controlled ablation.** The evidence that governed tools beat free-form SQL is an informal before-and-after from M4 (`docs/adr/0003-governed-tools.md`).

## What I would add for a client

- **A managed database.** Postgres for requests, approvals and audit rows, with backups and point-in-time recovery, instead of SQLite on an ephemeral disk.
- **SSO.** Named users and roles from the client's identity provider instead of two shared keys, so the audit log records a person.
- **A secrets manager.** Keys rotated and injected at runtime, not pasted into a dashboard.
- **Monitoring and alerting.** The JSON logs and `/v1/stats` shipped to a log store, with alerts on error rate, latency, LLM spend and an open circuit breaker.
- **Paid hosting.** No sleep, more than 0.15 CPU, a persistent disk, and several instances behind a load balancer, with the rate limiter moved to a shared store.
- **Multi-tenancy.** Data, keys, quotas and audit separated per client.
- **Real email delivery** through the client's provider, behind the same approval gate.

## Milestone roadmap

`docs/PLAN.md` holds the deliverables and acceptance criteria. `docs/AUDIT.md` explains why the plan changed.

| # | Milestone | Status |
|---|---|---|
| 1 | Data foundation (generator, ground truth, tests) | ✅ Done |
| M2 | Safe repo and true data, plus a Render deploy test | ✅ Done |
| M3 | Tools and knowledge | ✅ Done |
| M4 | Agent MVP | ✅ Done: 18 of 18 acceptance checks with a real LLM |
| M5 | Approval, verifier, failure handling | ✅ Done |
| M6 | Evaluation (32 cases) | ✅ Done, including the baseline (11 Nov) |
| M7 | Deploy and package | ✅ Live on Render; `v1.0.0` deployed 11 Nov and passed the smoke test. The backup video is still to record |
| C | Production-readiness extras | ✅ See `CHANGELOG.md` |

## License

MIT. See [`LICENSE`](LICENSE).
