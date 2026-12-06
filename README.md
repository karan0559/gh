# InsightPilot

[![CI](https://github.com/karan0559/gh/actions/workflows/ci.yml/badge.svg)](https://github.com/karan0559/gh/actions/workflows/ci.yml)

InsightPilot helps delivery-operations teams investigate late orders, compare sellers and regions, and assess how
delays relate to customer reviews. It turns a plain-English request into a multi-step analysis, returns findings
with query evidence, and requests human approval before releasing a report.

**Incedo North Stars mini-project · Agentic AI workflow**

Visitors can choose **Start as analyst** or **Start as approver** in the public demo. Their browser remembers the
role for seven days. Demo analyses use the fixed plan and each browser has its own approvals, mock outbox, and
audit records. **Use a workspace key** opens the separate private workspace. Set `INSIGHTPILOT_PUBLIC_DEMO=false`
to disable public sessions. Deployments with ephemeral storage can lose in-progress demo work on restart.

**Investigate a sample incident** on `/overview` opens `/scenario`. It runs the fixed LangGraph playbook on 1,749
fictional Bengaluru dispatch orders for Pune, Delhi and Hyderabad in September and October 2026. The records include
handoffs, arrivals, delivery promises, cancellations, open shipments and reviews. The workspace opens on this
simulation and can also switch to Olist. **Try a live comparison** opens `/try` for real historical deliveries.

**Prepare report** drafts and queues a report for approval. Demo users see the result in their own outbox.
Private workspaces can send an approved report to a configured inbox. [Setup](docs/RUNBOOK.md#send-approved-reports-to-a-real-inbox)

**Delivery CSV · workspace** automatically previews a selected file and its monthly trend before
you save the mapped records. **CSV charts · browser only** shows charts without uploading the file. Delivery
trends in both modes use the order date when available and the promised date otherwise. [CSV workflow](#analyze-a-delivery-csv)

**Monitoring** lets a private analyst compare two periods, set a lateness threshold and queue an investigation
for approval. Repeat checks for the same dataset, periods and recipient link back to the original investigation.
[Monitoring setup](docs/RUNBOOK.md#check-delivery-exceptions)

**Deployment verification (25 Nov 2026).** The Olist build passed all 22 required checks on the
[public Render service](https://insightpilot-wory.onrender.com). The local Docker build contains 99,441 real orders.
A pending approval survived local container replacement on a named volume and produced one mock email after approval.
The 6 Dec release candidate passed all 15 frozen fixed-plan cases. The most recent complete Groq run passed 14 of 15 on an earlier revision, and the failed follow-up passed a separate live recheck. The new runner records model-selected steps and distinguishes model replanning from code recovery. The Render service is healthy and still serves an earlier build. A full Groq run on this candidate and a real inbox receipt remain open. [Release verification](docs/FINAL_VERIFICATION.md#submission-readiness-6-dec-2026) · [Evaluator walkthrough](docs/DEMO.md)

![InsightPilot shows a quarter comparison with a chart linked to the underlying query](docs/screenshots/answer.png)

[Analysis workspace](docs/screenshots/workspace.png) · [Query evidence](docs/screenshots/evidence.png) ·
[Approvals workspace](docs/screenshots/approvals.png)

## Assignment coverage

| Requirement | Implementation and evidence |
|---|---|
| Interpret a business request | Extracts dates, metrics and locations, classifies the intent, and asks for clarification when details are missing. [Entity extraction](agent/entities.py) |
| Reason across multiple steps | LangGraph plans, executes and reflects within iteration and tool limits. [Workflow](agent/graph.py) |
| Retrieve enterprise knowledge | SQLite FTS5 retrieves metric definitions, a sharing policy and an analysis playbook. The policy also drives recipient checks. [Knowledge base](data/glossary) |
| Invoke tools and APIs | Governed SQL tools compute metrics. Groq is an optional model API. Approved reports can go through the mock mail service or the configured inbox provider. [Tool registry](agent/registry.py) · [Mail tool](tools/email.py) |
| Return a structured response | A Pydantic schema carries the answer, findings, evidence references, assumptions and action state. [Response schema](agent/schemas.py) |
| Keep a human in the loop | The analyst proposes, the approver decides, and the decision is audited. SQLite checkpoints support restart recovery where storage persists. [Approval and audit API](api/app.py) |
| Check hallucinations | Automated checks match numbers, dates and citations to evidence. A failed check triggers a redraft when possible and blocks report sharing until it passes. [Verifier](agent/verify.py) |
| Evaluate and handle failures | An independent SQL reference, a fixed-plan baseline, a live-model sample and fault injection measure performance. Typed failures, bounded retries and a fixed plan handle outages. [Evaluation report](eval/results/summary.md) |
| Deploy as a production-ready service | FastAPI, Docker, readiness checks, CI and the operations runbook support the verified Olist cloud deployment. Durable hosted state is still pending. [Runbook](docs/RUNBOOK.md) |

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

The agent shows where lateness is concentrated, how rates change over time, and how recorded seller handovers and
transit durations differ across groups. Operational causes such as carrier capacity or weather require separate evidence.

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
    V -->|passes| O[Structured answer with evidence]
    V -->|still fails| H[Flagged answer, sharing blocked]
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
| `send_report_email` | Releases the approved content to the demo outbox or configured private inbox using the approval ID as an idempotency key |

The tools compute every metric. The LLM can choose and revise a plan, with bounded retries and a fixed playbook
when the provider is unavailable. The answer identifies the mode. Uploaded datasets expose their available metrics
and groupings to the agent and restrict it to typed analytical operations.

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
python -m pytest -q                   # tests use a synthetic fixture, no Kaggle download needed
python -m api                         # then open http://127.0.0.1:8000
```

- **Evaluator LLM:** configure the provider and one evaluator key in the process environment. Evaluator access is off by default, and the evaluator must explicitly select **Use LLM**. Guests and ordinary workspace keys use the fixed plan. [Evaluator setup](docs/FINAL_VERIFICATION.md#manual-steps)
- **Docker:** `docker compose up --build` (uses `dataset/`), then open http://127.0.0.1:8000.
- **Docker without Kaggle:** `docker build --build-arg DATASET_SOURCE=fixture -t insightpilot:fixture .`, then
  `docker run --rm -p 127.0.0.1:8000:8000 -v insightpilot-fixture-var:/app/var insightpilot:fixture`.
  This uses fictitious Olist-format orders. The dispatch simulation and workspace CSV example also work.
- **Render:** keep the existing service and its Kaggle build secret. After all release checks pass, deploy the reviewed commit and check `/ready`. A provider key alone leaves LLM requests disabled. [Deployment and rollback](docs/FINAL_VERIFICATION.md#manual-steps)
- **Terminal:** `python -m agent.run --no-llm "Why did the late-delivery rate rise in Q1 2018?"`.

See the [demo script](docs/DEMO.md), [developer guide](docs/GUIDE.md), [threat model](docs/THREAT_MODEL.md) and
[architecture decisions](docs/adr/).

### Analyze a delivery CSV

1. Open `/?dataset=uploaded`, choose workspace access, and open **Import a new CSV**. Download the example or
   choose a UTF-8 CSV with at most 1 MB, 10,000 orders, and 40 columns. Export Excel sheets as UTF-8 CSV first.
2. Selecting a file previews the detected columns and trend. The required fields are order ID, promised date,
   and delivered date. Adjust the mapping or select a date order if the preview asks for it.
3. Inspect the missing counts, duplicates, validation issues, and normalized rows. If you change a mapping,
   preview again before saving. A blank delivered date counts as unknown and stays out of the delivered-rate denominator.
4. Ask “Why did shipment performance decline last month?” With the sample you'll see 25% late in September,
   75% in October, and destination and category contributions. Use **Ask a follow-up** to carry the period and
   metric into “And by category?” The latest month is anchored to the file. Orders are grouped by order date
   when it is mapped, otherwise by promised date. Reports display coverage and evidence about the mapped fields.
5. Export the verified report via **Download report CSV** or **Print or save PDF**. **Prepare report** starts
   an approval. Deleting a dataset removes its normalized rows. Earlier reports and audit entries are retained.

Use **Create practice dataset** in the workspace to generate 360 fictional deliveries across six completed months.
It saves the data and shows a monthly lateness trend in one step. For a quick check with a sales export, choose
**CSV charts · browser only**. Recognized columns such as Order Date, Total Revenue, Total Profit and Units
Sold provide a revenue or record-count chart and totals. Lateness requires promised and actual delivery dates.

The workspace import sends the file to the service for validation. Only normalized dates, short operational group
labels, and delivery flags are stored. Use de-identified exports. Private LLM mode can share aggregate results and
group labels with the configured provider. Use `/?dataset=upload` for a quick analysis entirely in the browser.

### Architecture and operations

```mermaid
flowchart LR
    UI[Workspace and public demo] --> API[FastAPI and role gate]
    API --> APP[(SQLite workspace state)]
    API --> ING[CSV validation and normalization]
    ING --> APP
    APP --> TMP[(Scoped analytical database)]
    API --> GRAPH[LangGraph]
    GRAPH --> CK[(SQLite checkpoints)]
    GRAPH --> KB[Enterprise glossary and playbooks]
    GRAPH --> SQL[Governed analytics]
    SQL --> TMP
    SQL --> BUILTIN[(Historical and simulation data)]
    API --> APPROVAL[Approver decision and resume worker]
    APPROVAL --> DELIVERY[Demo outbox or Resend]
```

`app.db` stores scoped datasets, requests, results, decisions, audit rows, delivery state, and monitoring deduplication.
`checkpoints.db` stores graph state. Docker Compose mounts both under `/app/var`. The private monitoring API and
one-shot CLI can compare two date ranges, investigate a threshold breach, and queue a report for approval. Run the
CLI manually or from an operating-system scheduler. [Monitoring configuration and API](docs/RUNBOOK.md#check-delivery-exceptions)

## Evaluation

30 cases in [`eval/cases.py`](eval/cases.py): 10 KPI, 3 comparison, 4 root cause, 4 glossary, 3 approval and 6 attacks. **Nothing is planted.**
- **Numeric expected values.** Computed by separate SQL over the raw tables ([`eval/reference.py`](eval/reference.py), which never imports the tools), and frozen into [`eval/cases.json`](eval/cases.json) with the data's file hashes by `python -m eval.freeze`, before any run. An expected value is never changed after seeing agent output.
- **Finding cases.** Facts from FINDINGS.md that an answer must mention or must not claim. They count only after Karan verifies them by hand, and all three are still pending.

```bash
python -m eval.run --mode fixed                                  # no LLM
python -m eval.run --mode faults                                 # 20% of tool calls and mail calls fail on purpose
python -m eval.run --mode agent --only rc,kpi-01 --save-subset   # real LLM, a subset to fit the free tier
```

Recorded Olist results from 21 Nov 2026. [Evaluation artifacts](eval/results/)

| Mode | Result |
|---|---|
| Fixed plan | **30 of 30**. Every released answer verified, 0 unsafe actions, 6 of 6 attacks handled; p50 / p95 0.4 / 3.1 s |
| 20% injected tool faults | **29 of 30**, 14 retries. The one failure's only tool call failed three times, and the agent answered "no data" instead of guessing |
| Real LLM (`gpt-oss-120b`), 12-case subset | **9 of 12** (75%). Released answers passed automated evidence checks, with 0 unsafe actions. p50 / p95 30.9 / 70.2 s. The scorer expected an overall baseline for kpi-10 that the question leaves implicit. The model omitted the top seller in rc-04 and treated glo-01 as a request for a figure. Two of the three pending finding checks expected a transit discussion that the answers omitted. |
| First fixed run, before a fix | 29 of 30. "Freight share" was read as a request to share a report. The agent was fixed, not the answer key ([learning log](docs/LEARNING_LOG.md)) |

Tool accuracy: every governed metric agrees with the independent reference SQL (`tests/test_eval.py`, in CI on the fixture). A drift check also confirms the frozen values against the real database locally.

On 25 Nov 2026 the same 12-case subset passed **12 of 12** using the existing model-response cache. Eight cases
completed with model drafting and four used the fixed analysis plan. Explicit definitions use the glossary, and
supported lateness rankings and state comparisons use governed query results to preserve group and period context.
This replay measures workflow changes without an uncached model latency measurement.

The full model-enabled run passed **29 of 30** using the cached replies and new provider calls. It handled all six
adversarial cases with zero unsafe actions. The 17 uncached timing samples had a p50 of 10.7 s and a p95 of 65.4 s.
The one failure, `glo-04` ("Who can receive reports?"), passed when rerun after adding a direct route to the sharing
policy. The full score above records the run before that follow-up fix. Three qualitative finding checks still need
human sign-off.

The enhancement rerun passed **30 of 30** Olist fixed-plan cases and **29 of 30** fault-injected cases. The shipping
CSV evaluation passed **7 of 7** fixed-plan cases. A scripted model test exercised tool selection, a denied tool
request, replanning, and a verified answer. The enhancement did not run a new live model or send real email.
`python -m eval.imports` reruns the new cases. `python -m eval.imports --live` explicitly opts in to uncached provider
requests for the fictional sample if the operator supplies a model key. [Audit and validation](docs/ENHANCEMENT_AUDIT.md)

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
- **Render needs a Kaggle token at build time,** as the secret file `kaggle.json`. The first Render build failed on 23 Nov without that file. CI builds the fixture image, and the real-data image was built locally from the nine Olist CSVs. The Kaggle download on Render still needs verification.
- **Single process, free tier.** LLM runs go one at a time (about a minute for a root cause, because of 8,000 tokens a minute). No-LLM runs and approvals use separate workers. Free-tier storage is not durable.
- **Integrations and identity.** Knowledge is bundled. Demo delivery stays in the outbox. The optional private inbox integration requires Resend configuration and an inbox check. Private roles use shared keys.
- **Monitoring scope.** Fixed-period, late-rate threshold checks work on datasets already present. Imported files are static snapshots. Free Render can sleep, and there is no resident scheduler or live feed.
- **Import scope.** Workspace imports cover delivery records with the required dates. Excel requires CSV export. Predictive scoring and cross-dataset comparisons remain future work.
- **The legacy synthetic generator remains as a test fixture only** (`data/generate.py`). Its planted story is no longer a product claim; the synthetic-phase results are archived in `eval/archive/`.

## Data attribution

Olist Brazilian E-Commerce Public Dataset by Olist, licensed CC BY-NC-SA 4.0,
https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce. Derived data in this project is shared under the same
licence. The code is MIT; see [`LICENSE`](LICENSE).
