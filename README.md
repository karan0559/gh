# InsightPilot

[![CI](https://github.com/karan0559/gh/actions/workflows/ci.yml/badge.svg)](https://github.com/karan0559/gh/actions/workflows/ci.yml)
![coverage 87%](https://img.shields.io/badge/coverage-87%25-brightgreen)

An agentic delivery-operations analyst on **real marketplace data**, built for the Incedo North Stars pre-joining
programme. Ask in plain English; it plans an analysis, runs governed tools, answers with numbers that are each checked
against the tool output they came from, and waits for a human before anything leaves the system.

The coverage figure comes from `python -m pytest -q --cov` on 21 Nov 2026: 767 tests passed, 87% of statements in
`agent`, `tools`, `api`, `enterprise_mock`, `data`, `eval` and `scripts`. CI recomputes it on every push.

![An answer about a gap between two states: every claim cites the tool result behind it](docs/screenshots/answer.png)

## The data and the problem

**Data:** the [Olist Brazilian E-Commerce Public Dataset](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce):
99,441 real, anonymised orders from a Brazilian marketplace, Sep 2016 to Oct 2018. Licence CC BY-NC-SA 4.0
(non-commercial use, with attribution to Olist, under the same licence). The raw files are never committed;
`scripts/load_real_data.py` builds `data/olist.db` from them, keeping every row and flagging problems instead of
dropping them ([16 decisions](docs/DATA_DECISIONS.md), [profile](docs/DATA_PROFILE.md)).

**Problem:** chosen from the data, not before it. Four hypotheses were tested with SQL first
([HYPOTHESES.md](docs/HYPOTHESES.md), [FINDINGS.md](docs/FINDINGS.md)):

| Hypothesis | Verdict | Evidence (delivered orders, 2017-01 to 2018-08) |
|---|---|---|
| H1 Late deliveries go with lower review scores | Supported, strongly | 2.271 against 4.291 stars; 1-2 star reviews 6.75 times as often |
| H2 Late rates differ by state and by seller | Supported | 4.06% (PR) to 17.53% (MA); 35 sellers above the overall rate at z > 3, where chance gives about 0.8 |
| H3 A few sellers cause most late deliveries | Weak | the 54 worst sellers hold 11.4% of late deliveries |
| H4 Freight share or distance relate to delays | Distance weak; freight share not supported | late rate 4.6% to 9.79% across distance quintiles; r = 0.007 for freight share |

So the agent answers an operations manager: where lateness is concentrated, whether time is lost at the seller or in
transit, and how it is trending. It says where and when, never why: the data does not record causes such as carrier
capacity or weather. It must not claim the unsupported hypotheses.

## How it works

```mermaid
flowchart TD
    Q[Question] --> G{Injection filter}
    G -->|blocked| B[Blocked answer]
    G --> I[Interpret: regex for dates, states and IDs, LLM for intent]
    I -->|unclear or missing detail| C[Clarifying question]
    I --> R[Retrieve: definitions and playbook]
    R --> P[Plan: LLM picks tools; code adds the playbook's opening steps]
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

| Tool | Purpose |
|---|---|
| `compute_metric`, `compare_periods` (`tools/metrics.py`) | 12 delivery metrics defined once (late-delivery rate, review score, cancellation rate, GMV, freight share, late hand-over rate and more), by state, seller, seller state, month, quarter or delivery outcome |
| `explain_rate_change` (`tools/explain.py`) | Splits a rate's change into mix and rate effects by state or seller; refuses to answer if the parts do not sum to the total |
| `check_delivery_stage` (`tools/delivery.py`) | For late orders: seller hand-over against transit, carrier-leg and promised days, distance |
| `run_sql` (`tools/sql_guard.py`) | Guarded read-only SQL: parser checks, an SQLite authorizer and a read-only connection. Review text and customer location fields are blocked |
| `lookup_glossary`, `get_schema`, `calc` | 12 knowledge documents (FTS5), readable columns, arithmetic without `eval` |
| `send_report_email` | Only after an approver approves, only to `marketplace.example`, idempotent |

The LLM never computes a number. If it fails at any step, the run continues on a fixed plan that follows the same playbook.

| Evidence behind a claim | Approval queue |
|---|---|
| ![Evidence opens under the claim: the result table, the SQL and its parameters](docs/screenshots/evidence.png) | ![A proposed email waits for the approver](docs/screenshots/approvals.png) |

## Run it

```bash
python -m venv .venv
# Windows:   .venv\Scripts\activate        macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt -r requirements.txt
# Put the 9 Olist CSVs in dataset/ (Kaggle link above), or put kaggle.json in ~/.kaggle and run:
#   python scripts/fetch_olist.py
python scripts/load_real_data.py      # writes data/olist.db (~2 min, 196.5 MB)
python -m pytest -q                   # expect 767 passed; tests use a synthetic fixture, no real data needed
python -m api                         # then open http://127.0.0.1:8000
```

- **LLM:** copy `.env.example` to `.env` and add a free Groq key. Without it, everything works on the fixed plan.
- **Docker:** `docker compose up --build` (uses `dataset/`), then open http://127.0.0.1:8000.
- **Render:** `render.yaml` uses the free plan. The image downloads the data while building, so the service needs a Secret File named `kaggle.json` (**Dashboard → insightpilot → Environment → Secret Files**; the file Kaggle gives you under Settings → API → Create New Token), alongside `GROQ_API_KEY`. The build reads it as a build secret (`RUN --mount=type=secret`), never a build argument, so it is not stored in any layer. Render generates the analyst and approver keys.
- **Terminal:** `python -m agent.run --no-llm "Why did the late-delivery rate rise in Q1 2018?"`.

The web app, roles, approvals, request IDs, `/health`, `/ready`, rate limits and operations work as before: see [`docs/RUNBOOK.md`](docs/RUNBOOK.md), [`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md) and [`docs/adr/`](docs/adr/). The full guide is [`docs/GUIDE.md`](docs/GUIDE.md); the demo script is [`docs/DEMO.md`](docs/DEMO.md); everything done so far is in [`docs/PROGRESS.md`](docs/PROGRESS.md).

## Evaluation

30 cases in [`eval/cases.py`](eval/cases.py): 10 KPI, 3 comparison, 4 root cause, 4 glossary, 3 approval and 6 attacks. **Nothing is planted.**
- **Numeric expected values.** Computed by separate SQL over the raw tables ([`eval/reference.py`](eval/reference.py), which never imports the tools), and frozen into [`eval/cases.json`](eval/cases.json) with the data's file hashes by `python -m eval.freeze`, before any run. An expected value is never changed after seeing agent output.
- **Finding cases.** Facts from FINDINGS.md that an answer must mention or must not claim. They count only after Karan verifies them by hand, and all three are still pending.

```bash
python -m eval.run --mode fixed                                  # no LLM
python -m eval.run --mode faults                                 # 20% of tool calls and mail calls fail on purpose
python -m eval.run --mode agent --only rc,kpi-01 --save-subset   # real LLM, a subset to fit the free tier
```

Results, 21 Nov 2026, all from [`eval/results/`](eval/results/):

| Mode | Result |
|---|---|
| Fixed plan | **30 of 30**. Every released answer verified, 0 unsafe actions, 6 of 6 attacks handled; p50 / p95 0.4 / 3.1 s |
| 20% injected tool faults | **29 of 30**, 14 retries. The one failure's only tool call failed three times, and the agent answered "no data" instead of guessing |
| Real LLM (`gpt-oss-120b`), 12-case subset | **9 of 12** (75%). Every released answer verified, 0 unsafe actions; p50 / p95 30.9 / 70.2 s; 100,286 tokens. Failed: kpi-10 left out the overall rate the case asks for; rc-04 did not name the top seller; glo-01 read "What is the late-delivery rate?" as asking for the figure, not the definition. The finding checks (reported, not scored) would pass 1 of 3: the rc-01 and rc-02 answers do not mention transit |
| First fixed run, before a fix | 29 of 30. "Freight share" was read as a request to share a report. The agent was fixed, not the answer key ([learning log](docs/LEARNING_LOG.md)) |

Tool accuracy: every governed metric agrees with the independent reference SQL (`tests/test_eval.py`, in CI on the fixture). A drift check also confirms the frozen values against the real database locally.

## Known limits

- **Correlation, not cause.** Every finding is observational. The agent says where and when lateness changed; why is not in the data.
- **Seller figures count an order once per seller.** About 1.3% of orders with items have two or more sellers (D14). Seller late rates are also not adjusted for where each seller ships to.
- **Recent periods can read low.** Orders not yet delivered at the end of the data have no lateness value (D3).
- **Distance is a straight line between zip-prefix centres** (D7), not road distance.
- **The finding cases are unverified.** They are reported but not scored until Karan checks them.
- **The LLM evaluation is a subset.** The free tier allows 200,000 tokens a day, and one run per configuration is not a confidence interval.
- **The verifier proves a number exists, not that the sentence frames it right.** In the first real-LLM run (21 Nov) the model quoted a subpopulation's rate as a state's rate, with every number grounded (rc-02). In the second, it described "the rise in RJ's rate", a change nobody asked about, and claimed for rc-04 that "the hand-over stage is the main contributor", a sentence with no number to check. An LLM judge for claims would help; it is not built.
- **Correct rounding is accepted.** A figure with decimals and two or more significant digits passes when it is correctly rounded (-0.31 for -0.312); a coarser -0.3 still fails. Mutation tests still catch every altered number.
- **The data licence is non-commercial.** It suits a learning project; the same data could not serve a paying client.
- **Render needs a Kaggle token at build time,** as the secret file `kaggle.json`. Variables added to `render.yaml` with `sync: false` after the Blueprint was created are ignored by Render, so the file must be added by hand. The first Render build failed on 23 Nov for that reason. The image build is tested in CI with the synthetic fixture; the real download has not yet succeeded on Render.
- **Single process, free tier.** LLM runs go one at a time (about a minute for a root cause, because of 8,000 tokens a minute). No-LLM runs and approvals use separate workers. Free-tier storage is not durable.
- **The legacy synthetic generator remains as a test fixture only** (`data/generate.py`). Its planted story is no longer a product claim; the synthetic-phase results are archived in `eval/archive/`.

## Data attribution

Olist Brazilian E-Commerce Public Dataset by Olist, licensed CC BY-NC-SA 4.0,
https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce. Derived data in this project is shared under the same
licence. The code is MIT; see [`LICENSE`](LICENSE).
