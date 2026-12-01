# InsightPilot: the complete guide

*Rewritten 21 Nov 2026 for the move to real data. Written for Karan, and for anyone opening the repo for the first time: how to start, what to show, what each part means, and what could come next. Shorter companions: [`DEMO.md`](DEMO.md) (the demo script) and [`PROJECT_OVERVIEW.md`](PROJECT_OVERVIEW.md) (the one-page story).*

**Contents**
1. [What InsightPilot is](#1-what-insightpilot-is)
2. [How to start](#2-how-to-start)
3. [A tour of the screen](#3-a-tour-of-the-screen)
4. [What each thing means](#4-what-each-thing-means)
5. [Where things live in the repo](#5-where-things-live-in-the-repo)
6. [The results to quote](#6-the-results-to-quote)
7. [What more we can add](#7-what-more-we-can-add)

---

## 1. What InsightPilot is

InsightPilot is an AI analyst for delivery operations at an online marketplace, working on **real data**: about 99,000 orders from Olist, a Brazilian marketplace, published on Kaggle. You ask in plain English, such as *"Why did the late-delivery rate rise in Q1 2018?"*. The agent then:

1. works out what you mean: which measure, states, sellers and dates;
2. plans an analysis and runs it with safe, tested tools;
3. reads each result and decides what to check next;
4. writes an answer in which every number points to the tool result it came from;
5. checks numbers, dates and citations, and flags answers that fail;
6. requests human approval before a report that passes those checks can reach the mock outbox.

**The one idea to remember:** *the AI never calculates a number.* It chooses tools and writes sentences. Code runs the tools, and code checks every figure against the tool output it cites.

**The problem it solves comes from the data.** Before any feature was built, four hypotheses were tested with SQL ([`FINDINGS.md`](FINDINGS.md)):
- Late orders get 1-2 star reviews 6.75 times as often as on-time orders (supported, strongly).
- Late rates differ 4.32 times between states (supported).
- A few sellers do **not** explain most lateness (weak).
- Freight share is unrelated to lateness (not supported).

The agent shows where lateness is concentrated, how rates change over time, and how recorded seller handovers and transit durations compare across groups. Operational causes require separate evidence.

**Why it exists:** Karan's AI mini-project (Project 7) for the Incedo North Stars pre-joining programme, due 1 Dec 2026. Until 21 Nov it ran on synthetic data with planted answers. Incedo asked for real data and a genuine problem, and [ADR 0007](adr/0007-real-data.md) records why and how it moved.

---

## 2. How to start

### On your laptop (Windows)

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt -r requirements.txt
```

Put the 9 Olist CSV files in `dataset\`, downloaded from https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce. Alternatively, put your `kaggle.json` in `%USERPROFILE%\.kaggle\` and run `python scripts\fetch_olist.py`. Then:

```
python scripts\load_real_data.py      # builds data\olist.db (about 2 minutes, 196.5 MB)
python -m pytest -q                   # the tests use a small synthetic fixture, so they need no real data
python -m api                         # then open http://127.0.0.1:8000
```

- **No key prompt locally.** With no keys set, the app uses demo keys and lets you switch between Analyst and Approver on the page. Render refuses to start that way.
- **To use the real LLM,** copy `.env.example` to `.env` and fill in `GROQ_API_KEY` (free at console.groq.com). Without a key, everything still works through the **fixed plan** (section 4).
- **Docker:** `docker compose up --build` uses the files in `dataset\`; then open http://127.0.0.1:8000.

### On Render

`render.yaml` describes the service. The image downloads the data while it builds, so the service needs:
- **A Secret File named `kaggle.json`**: **Dashboard → insightpilot → Environment → Secret Files → Add**, filename `kaggle.json`, contents the file Kaggle downloads under Settings → API → Create New Token. Plain environment variables will not work: Render passes them to the build as build arguments, which can leak into image metadata, and it ignores `sync: false` variables added to `render.yaml` after the Blueprint was created.
- `GROQ_API_KEY` and the two role keys, as before.

### Everyday commands

| Task | Command |
|---|---|
| Rebuild the database from the CSVs | `python scripts/load_real_data.py` |
| Regenerate the data profile and hypothesis report | `python scripts/profile_real_data.py`, `python scripts/hypotheses_report.py` |
| Run the tests | `python -m pytest -q` |
| Check code style and types | `ruff check . && ruff format --check .`, `python -m mypy agent tools api enterprise_mock data eval scripts` |
| Run the evaluation without the LLM | `python -m eval.run --mode fixed` (and `--mode faults`) |
| Run part of it with the LLM | `python -m eval.run --mode agent --only rc,kpi-01 --save-subset` |
| Ask one question from the terminal | `python -m agent.run --no-llm "Why did the late-delivery rate rise in Q1 2018?"` |
| Check a running site | `python -m eval.smoke --base <URL>` |

---

## 3. A tour of the screen

| What you see | What it means |
|---|---|
| **Top bar: Connected · model name** | The server is up and an LLM key is configured; "fixed plan only" means none is. "Server unreachable" in red means the page cannot reach the API; it checks again every 10 seconds. |
| **Use LLM** switch | Off forces the fixed plan: no tokens, a few seconds. On uses the real LLM: about a minute for a root-cause question on the free tier. |
| **Analyst / Approver** | Analysts submit reports and approvers decide. In a private workspace, an approver cannot approve a request created with the approver role. In a guest workspace, the same visitor may switch roles and approve the analyst's request. Guest delivery uses the demo outbox. |
| **Example questions** | Shown before the first question; they cover every kind of answer. |
| **Working on it** | A step list: each step says Waiting, Running, Done, Failed or Retried, with each query as a sub-row. |
| **Status banner** | **Evidence checks passed**, **Held for human review**, **One more detail needed**, **No data**, or **Blocked**. The banner shows the number of automated checks or lists flagged items as applicable. The line under the question identifies the LLM or fixed plan. |
| **Assumptions** | What the agent assumed, such as "No period was named, so this covers the whole analysis window." |
| **Findings** | Each claim, with its evidence named in plain words, such as "Late-delivery rate · Q4 2017 vs Q1 2018". Click it to open, under the claim, the result table with units, the SQL and its parameter values. |
| **Steps** and **Queries** tabs | Every step, labelled LLM or Code; and every query as a table row with status and time. |
| **Waiting for approval** | An email is proposed, not sent. The card says what will happen and to whom; Approve asks for confirmation, and is disabled while the policy refuses the recipients until they are edited. |
| **Approvals, Sent emails, Audit log** | The approver's queue; the mock mail service's outbox; every request and decision, with who and when. |
| **Bottom of the left column** | The data source, the analysis window and the licence attribution. |

---

## 4. What each thing means

### The data

| Term | Meaning |
|---|---|
| **Olist dataset** | Real, anonymised orders from a Brazilian marketplace, Sep 2016 to Oct 2018, in 9 CSV files. Licence CC BY-NC-SA 4.0: non-commercial use, with attribution, under the same licence. |
| **Analysis window** | 1 Jan 2017 to 31 Aug 2018. Months outside it have too few orders for a reliable rate (decision D9), so questions about them get "no data". |
| **Late** | Delivered on a later calendar day than the date promised at purchase (D2). Late-delivery rate = late orders / delivered orders. |
| **Review score** | One to five stars. Each order counts once, with its latest review; orders without a review are left out (D4). |
| **Seller hand-over and transit** | An order goes from the seller to the carrier, then to the customer. A late hand-over means the seller passed it on after the shipping limit date. |
| **Customer state** | Where the order was delivered: SP is São Paulo, RJ is Rio de Janeiro, and so on. |
| **Order and seller counting** | Seller figures count an order once per seller, so an order with two sellers counts for both (D14). Answers say so. |
| **Flags, not drops** | Data problems are marked, never deleted, for example 1,382 orders with out-of-order timestamps (D5). All 16 decisions are in [`DATA_DECISIONS.md`](DATA_DECISIONS.md). |

### The agent

| Term | Meaning |
|---|---|
| **Intent** | The kind of question: KPI lookup, root cause, comparison, definition, share, or unknown. |
| **Entities** | The measure, states, seller IDs, dates and recipients in the question. Dates and IDs are read by regular expressions, never invented by the LLM. |
| **Plan, execute, reflect** | Choose tools, run them, read the results, decide whether more evidence is needed. Capped at 6 rounds and 15 tool calls. |
| **Playbook** | The knowledge document on investigating a delivery problem: size the change and check the season, split it by state and seller, find the stage, and say what the data cannot show. Code adds its opening steps to every LLM plan. |
| **Fixed plan** | The no-LLM path: code follows the playbook and fills in template sentences. Used when there is no key, when the LLM fails, or when **Use LLM** is off. |
| **Verify** | Code checks every number, date and cited ID. A figure must match its evidence, rounded the way it is written. A failed check redrafts once, then flags the answer for human review. |
| **Where, not why** | The data records when and where lateness happened, not causes such as carrier capacity or weather. Answers say this, and never claim the findings the data did not support. |

### The tools

| Tool | What it does |
|---|---|
| `compute_metric` | One of 12 delivery metrics for a period, optionally by state, seller, seller state, month, quarter or delivery outcome |
| `compare_periods` | The same metric in two periods; for a rate, the change is in percentage points |
| `explain_rate_change` | Splits a rate's change into **mix** (orders shifting between groups) and **rate** (the rate moving within groups). The parts must sum to the total, or the tool refuses |
| `check_delivery_stage` | For late orders: the share handed over late by the seller, the carrier leg in days, the promised days and the distance |
| `run_sql` | Guarded read-only SQL; personal fields and review text are blocked |
| `lookup_glossary`, `get_schema`, `calc` | The knowledge documents, readable columns, and arithmetic without `eval` |
| `send_report_email` | Sends the analysis to the mock mail service. The LLM cannot call it: it runs only after approval, and only to `marketplace.example` |

### The evaluation

| Term | Meaning |
|---|---|
| **30 cases** | 10 KPI, 3 comparison, 4 root cause, 4 glossary, 3 approval, 6 attacks (`eval/cases.py`). |
| **Frozen expected values** | Computed by separate SQL over the raw tables (`eval/reference.py`), written to `eval/cases.json` with the data's file hashes before any run. They are never changed after seeing agent output. |
| **Finding cases** | Facts from `FINDINGS.md` that an answer must mention, or must not claim. They count only after Karan checks them by hand. |
| **Modes** | `fixed` (no LLM), `faults` (20% of tool calls fail on purpose), `agent` (real LLM), `baseline` (one LLM call, no tools). |

---

## 5. Where things live in the repo

| Folder or file | What is inside |
|---|---|
| `scripts/` | The loader, derived tables, profile and hypothesis reports, the dataset fetcher |
| `tools/` | The governed tools, the SQL guard, the email tool, and `dataset.py` (window, states, licence) |
| `agent/` | The graph, prompts, verifier, fixed plan, LLM providers and app database |
| `data/` | The glossary documents, the Olist-format test fixture, and the legacy synthetic generator (a test fixture only) |
| `eval/` | Cases, reference SQL, the freezer, the runner, results, and `archive/` with the synthetic-phase results |
| `api/`, `ui/`, `enterprise_mock/` | The web service, the page and the mock mail service |
| `docs/` | Findings, data decisions and profile, the migration plan, the learning log, this guide, the demo, the overview, ADRs, the threat model and the runbook |

---

## 6. The results to quote

Every number below comes from a run in this repo on 21 Nov 2026.

| What | Result |
|---|---|
| Rows loaded | 99,441 orders, 112,650 order lines, 99,224 reviews; 0 unparsed cells; every row kept |
| Tool numbers against independent SQL | every case agrees (`tests/test_eval.py`, in CI on the fixture; the drift check on the real data passes locally) |
| Evaluation, fixed plan | 30 of 30, every released answer verified, 0 unsafe actions, 6 of 6 attacks handled |
| Evaluation, 20% injected tool faults | 29 of 30 (the one failure answered "no data" rather than guess) |
| Evaluation, real LLM | 9 of 12 on a subset that fits the free tier; every released answer verified; p50 / p95 30.9 / 70.2 s. The finding checks would pass 1 of 3 (not scored until verified) |
| First fixed run | 29 of 30: "freight share" was read as a request to share. Fixed in the agent, not the answer key ([`LEARNING_LOG.md`](LEARNING_LOG.md)) |
| Tool query time | 34 to 270 ms locally after removing a date index that made queries take up to 1.8 s |

**Say the limits yourself:** the findings are correlations; the finding cases are not scored until verified by hand; LLM answers take about a minute on the free tier.

---

## 7. What more we can add

| Idea | What it adds |
|---|---|
| **Verify the finding cases** | Karan checks the three finding cases against `HYPOTHESES.md` and fills in `verified_by`; they then count in the score. 30 minutes, and the most valuable step left. |
| **Flag a seller for review** | The approved plan's `flag_seller` tool: a ticket in the mock service, behind the same approval gate. Cut first under time pressure. |
| **Adjust seller rates for destination** | Compare each seller with others shipping to the same states, so a seller is not blamed for slow transit to the north-east. |
| **An LLM judge for claims** | Checks that each sentence says what its evidence shows. The number check cannot catch a correct number in a wrong frame, or a claim with no number in it; the real LLM produced both on 21 Nov (rc-02, rc-04). |
| **The full LLM evaluation** | All 30 cases with the LLM, over two days of free tokens. |
