# InsightPilot: project overview

*Last updated 21 Nov 2026. This is the one-page story of the project. Section 0 is the move to real data; sections 1 onwards describe the synthetic phase up to v1.0.0 (11 Nov) and remain as its history. For setup and known limits, see the [`README`](../README.md).*

Statements about Incedo are labelled: **CONFIRMED** (stated by Incedo, as Karan quoted it), **INFERENCE**, or **RECOMMENDATION**.

---

## 0. 21 Nov: from planted answers to real data

**CONFIRMED (Incedo, in a meeting reported by Karan on 21 Nov):** they care most about a real-life dataset and a genuine business problem, and about learning how production systems work. Deployment is good enough, and failing is fine if the learning is shown. This supersedes the "synthetic data only" line in the original brief (section 1).

**What changed:**
- **The data.** The agent now runs on the Olist Brazilian E-Commerce Public Dataset: about 99k real orders, CC BY-NC-SA 4.0.
- **The problem was chosen from the data.** Four hypotheses were tested with SQL first, and only the supported ones shaped it: late deliveries go with low reviews, and lateness is uneven across states, sellers and delivery stages ([`FINDINGS.md`](FINDINGS.md)).
- **What stayed the same.** The agent's architecture is unchanged; the tools, glossary, prompts and evaluation were rebuilt ([ADR 0007](adr/0007-real-data.md)).

**What the evaluation now proves, and does not:**
- Expected numbers are frozen from separate SQL before any run.
- Nothing is planted.
- Findings count only after a human checks them.
- Answers say where and when, never why, because the data does not record causes.

**What was learned:** the planted story's failure (5 Nov), a slow index, a too-strict verifier, and a bug found by the first real evaluation run are all in [`LEARNING_LOG.md`](LEARNING_LOG.md), with measured numbers.
---

## 1. What InsightPilot is

InsightPilot is an AI agent that answers business questions about sales data for a fictional retailer, NovaRetail. You ask in plain English, for example *"Why did North net revenue drop in Q3 2026?"*. The agent then:

1. works out what you are asking and which dates, regions and products you mean,
2. plans an analysis and runs it with safe, deterministic tools,
3. reads each result and decides what to check next,
4. writes an answer in which every number and every claim points to the tool result it came from,
5. checks that answer before releasing it, and asks a human before anything leaves the system.

**Why it exists.** It is Karan's AI mini-project (Project 7) for the Incedo North Stars pre-joining programme.

**CONFIRMED** requirements, from Karan's brief:
- Build an agentic AI workflow that interprets a business request and reasons across multiple steps.
- It must retrieve enterprise knowledge, invoke external tools or APIs, and produce a structured response.
- It needs human-in-the-loop approval, hallucination checks, evaluation metrics and failure handling.
- It must be deployed as a production-ready service.
- Free tiers only, synthetic data only, and secrets kept in environment variables.
- The deadline is 1 Dec 2026, with an internal target of 28 Nov.

**The core design idea:** the LLM never computes a number. It chooses tools and writes sentences. Code runs the tools, enforces the limits, and checks every number in the answer against the tool output it cites.

---

## 2. How each requirement is met

| Requirement (CONFIRMED) | How InsightPilot meets it | Status |
|---|---|---|
| Interprets a business request | A regex pre-pass reads dates, IDs and filters, and an LLM classifies the intent | ✅ Built, proven with a real LLM |
| Reasons across multiple steps | A plan, execute and reflect loop, capped at 6 turns and 15 tool calls | ✅ Built, proven with a real LLM |
| Retrieves enterprise knowledge | 12 glossary, policy and playbook documents, searched with SQLite FTS5 | ✅ Built |
| Invokes external tools and APIs | 8 governed tools the LLM can call, plus `send_report_email`, which only the approval step can run. The LLM API is external, and email goes to a separate mock mail service with fault injection | ✅ Built |
| Structured response | A Pydantic v2 `AgentResponse` that rejects unknown fields | ✅ Built |
| Human-in-the-loop approval | LangGraph `interrupt()` with SQLite checkpoints, approver key, approval queue, audit log; the gate is enforced in the tool | ✅ Built, survives a restart |
| Hallucination checks and evaluation | Every number, date and citation is checked against evidence, with one redraft before a human flag. 32-case evaluation in four modes | ✅ Built; results in the README |
| Failure handling | Typed tool errors, retries on rate limits, a fallback provider, a fixed no-LLM plan, a circuit breaker, idempotency keys, and fault injection | ✅ Built |
| Deployment as a service | Live at https://insightpilot-wory.onrender.com. Non-root pinned Docker image, `/health` and `/ready`, request IDs in JSON logs, rate limits, CI with pip-audit and gitleaks | ✅ `v1.0.0` deployed 11 Nov; smoke test 21 of 21 |

---

## 3. Architecture

```mermaid
flowchart TD
    Q[Question] --> I[Interpret: regex for facts, LLM for intent]
    I -->|unclear or missing detail| C[Clarifying question]
    I -->|outside the data| N[No data]
    I --> R[Retrieve: definitions and playbook]
    R --> P[Plan: LLM picks tools]
    P --> X[Execute: code runs tools, typed errors]
    X --> F{Reflect: LLM reads results}
    F -->|more evidence needed, within limits| X
    F -->|done or limit reached| D[Draft: LLM writes claims with evidence IDs]
    D --> V{Verify: numbers, dates, citations}
    V -->|fails once| D
    V -->|passes, or fails twice and is flagged| O[Validated JSON answer]
```

If the LLM fails at any step, through a timeout, a rate limit or bad output, the run switches to a **fixed plan** that follows the playbook and writes a template answer. The agent never crashes because of the model.

### The tools

| Tool | What it does | Why it is safe |
|---|---|---|
| `compute_metric`, `compare_periods` | Five governed metrics by region, product, channel, segment or customer | Net revenue is defined in exactly one place |
| `decompose_change` | Splits a change into gross, discount and refund effects, by dimension | Fails loudly if the parts do not add up |
| `check_evidence` | The playbook's four cause checks: stockouts, return reasons, customers who stopped ordering, campaigns that ended | Tested SQL with bound parameters. Added after real runs, see section 5 |
| `run_sql` | Free-form read-only SQL | Three independent layers, and 73 attack queries rejected in tests |
| `lookup_glossary` | Definitions, policies and the analysis playbook | Plain-word search, so user text cannot reach FTS5 as query syntax |
| `get_schema`, `calc` | Readable columns, and arithmetic without `eval` | PII and order notes are never shown |

### Data

The data is a synthetic two-year dataset: 56,302 orders, 169,221 order lines and 6,510 returns, at seed 42. It contains a planted story with four real causes and one distractor:

| Planted | What happened | Size (raw-SQL estimate) |
|---|---|---|
| Headline | North net revenue fell **31.62%**, from ₹245.14M in Q2 2026 to ₹167.63M in Q3 | ₹77.50M |
| D1 | Stockout of P-26 in North, Aug–Sep 2026 | ₹6.31M |
| D2 | Campaign C-03 (12% discount) ended 30 Jun 2026 | ₹14.73M |
| D3 | B2B customer CU-B001 stopped ordering after 30 Jun | ₹8.22M |
| D4 | Returns spike on P-16 (defective batch) | ₹4.22M |
| Distractor | South dips every Q3, but is flat year on year | Seasonal |

The data also contains traps the agent must handle: duplicate orders, orders with no region, five prompt-injection texts hidden in order notes, and a column named `revenue` that is actually gross.

---

## 4. What has been done

| Milestone | What was delivered | Evidence |
|---|---|---|
| **M1** Data foundation | Deterministic generator, ground truth file, tests | Tests pass |
| **Audit** (5 Nov) | Found that the original data did not support the planned story, even though all 35 tests passed: D2 pointed the wrong way, and D1 and D4 were about 2% each | `docs/AUDIT.md` |
| **M2** Safe repo and true data | Data fixed so each driver is at least 5% of the drop, materiality tests added, private GitHub repo, CI on Python 3.11 to 3.13, and a Render free-tier Docker test | Render: 92.8 MB peak of 512 MiB; wake-up 22.5 s after 17 min idle |
| **M3** Tools and knowledge | Metric layer, SQL guard, decomposition, glossary, calculator, and independent driver estimates | Tool numbers match independent SQL to ₹0.01 |
| **M4** Agent MVP | LangGraph agent, provider layer, verifier, fixed-plan fallback, CLI, and the `check_evidence` tool | **18 of 18 acceptance checks pass with a real LLM** (Groq `gpt-oss-120b`) |
| **Frontend** | One hand-built page served by FastAPI: live steps, clickable evidence, approval queue | Screenshots in `docs/screenshots/` |
| **M5** Approval and failure handling | `interrupt()` with SQLite checkpoints, approver role, audit log, mock mail service, idempotency, circuit breaker, mutation-tested verifier | A pending approval survived a container restart and sent exactly one email |
| **M6** Evaluation | 32 cases with independent reference SQL, in four modes, plus a no-tools baseline | 28 of 32 with the LLM, against 1 of 32 for the baseline (11 Nov) |
| **M7** Deploy and package | Docker, Render Blueprint, demo script | Live since 6 Nov |
| **Batch C** Production readiness | ADRs, threat model, request IDs, health checks, rate limits, security scans, backups, load test, MIT License | `v1.0.0`, CI green, deployed 11 Nov |

**The M4 result with a real LLM, 6 Nov.** The question was "Why did North net revenue drop in Q3 2026?".

The model did all of this itself:
- compared peers and the year before,
- broke the fall down by product, channel and customer,
- then ran four evidence checks aimed at the specific products and customers that fell.

It found **3 of the 4 drivers**: the P-26 stockout, the P-16 returns spike, and CU-B001 stopping. Every number passed verification. It ran the campaign check but left C-03 out of its answer, which is a real miss. The full trace is in [`sample_runs/m4_root_cause_real_llm.json`](archive/sample_runs/m4_root_cause_real_llm.json).

**Without an LLM,** the fixed plan finds all four drivers. It correctly lists P-21, the largest fall but with no planted cause, as "no cause found", and calls South's dip seasonal.

---

## 5. What was learned (worth telling a reviewer)

Each of these was found by running the system rather than by reading code. Each one now has a test.

1. **The tests passed, but the data was wrong.** In the 5 Nov audit, all 35 tests passed while the planted story was not true in the data. Tests now check how big each driver is, not just whether it exists.
2. **Zero stock is not a stockout.** The inventory data has 239 scattered zero-stock weeks where products kept selling. The agent first called these stockouts. A stockout now requires sales to stop as well.
3. **A partial match is not a definition.** "Customer lifetime value" was answered with the AOV document, because of the word "value". Undefined terms are now refused.
4. **Free-tier limits shape the design.** Groq's free tier allows 8,000 tokens a minute, confirmed by Groq's own error message, and it counts the full `max_tokens` up front. One root-cause run uses about 16,000 tokens, so the agent must wait out the limit, and it now reads Groq's "try again in X s".
5. **The model's mistakes were specific and fixable:**
   - It read 20 rows of a longer result and drew conclusions about all of them.
   - It read a positive "discount effect" as "higher discounts".
   - It wrote product IDs with a non-breaking hyphen.
   - It tried native function calls, which Groq rejects.
   - It sent periods in a different text format.

   Each now has a fix and a test.
6. **Governed tools beat free-form SQL.** With only `run_sql`, the model found 0 of 4 drivers across three runs. Its queries were too coarse: summing stock over a quarter hides zero-stock weeks. After the four checks became one tested tool, it found 3 of 4 on the next run. The same reasoning lies behind the metric layer: let the model choose what to check, and let tested code decide how.

---

## 6. Honest limits today

The full list is in the README. These matter most:
- **The verifier proves a number exists in its evidence, not that the sentence is right.** It ignores sign, and it cannot judge a claim of cause. In the real run, the model wrote "higher refunds (+₹2.00M)": the number is right, but the sign is muddled.
- **Driver recall with the LLM is 69%, against an 80% target** (11 Nov). The model runs the campaign check but never names C-03 in its answer. Without the LLM, the fixed plan finds all four.
- **Real-LLM results vary between runs.** Two full runs scored 31 and 28 of 32. One run per configuration is not a confidence interval.
- **Speed.** p50 / p95 were 93.7 s / 232.7 s with the LLM, against a 25 s target, mostly waiting out the free tier's 8,000 tokens a minute. Without the LLM: 0.4 s / 6.2 s.
- **Free hosting has no durable disk.** On Render, `app.db` (approvals, audit) is lost on a restart or redeploy, and the service sleeps when idle.
- **The story is reliable at seed 42 only,** and the data is cleaner than real data.
- **Tool timeouts are fixed at 5 s.** On a busy laptop, a test run once took 25 minutes and two tests hit timeouts. Both pass when the machine is idle.

---

## 7. What is next

### Done 6 Nov: a web frontend (requested by Karan)

The plan said Swagger only. Karan asked for a professional frontend, so this changed the plan.
- **What was built:** a FastAPI backend (`python -m api`) that serves one hand-built page, with no Streamlit and no build step.
  - The page shows the agent's steps live while it works.
  - It shows the answer with status and verification badges, and each finding with clickable evidence.
  - Clicking a piece of evidence opens a panel with the exact tool result and the SQL that ran.
  - The full reasoning trace labels each step as LLM or code.
  - It has a light and dark theme and works on a phone.
- **Safety:** the page inserts tool results only as text, never as HTML, so injected text in the data cannot run, and it loads nothing from other sites. Tests enforce both rules.
- **Why FastAPI:** M5's approval API needs it anyway, so this has delivered part of M5 early.
- **Since M5,** runs, approvals and audit rows are stored in `app.db`, so a restart no longer forgets them.

### After that: "bring your own data" (requested by Karan on 6 Nov)

Karan asked whether the agent could answer questions on data he provides. It can, with limits:
- **What works on any SQLite file:** `get_schema`, `run_sql` with the same guard, and `calc`. The LLM plans and reflects in the same way.
- **What does not carry over:** the governed metrics, the decomposition, the evidence checks and the glossary are written for NovaRetail's tables. On unknown data, answers would rest on model-written SQL, and section 5 shows that is much less reliable.
- **Safety:** any column not classified as safe must be treated as possible PII and blocked until someone marks it.
- **RECOMMENDATION:** upload a SQLite or CSV file and ask questions in a clearly labelled "exploratory" mode. Keep this as the stretch goal after M6, as planned.

### Remaining milestones

| Milestone | What | Target dates |
|---|---|---|
| ~~Frontend~~ | Done 6 Nov | |
| ~~**M5**~~ | Done 6 Nov: approval, audit, mock mail service, circuit breaker, idempotency, guardrails, mutation tests | |
| ~~**M6**~~ | Done; the baseline ran 11 Nov | |
| ~~**M7**~~ | Live on Render; `v1.0.0` deployed 11 Nov | |
| ~~**Batch C**~~ | Done 11 Nov | |
| **Left for Karan** | Record the backup video from `docs/DEMO.md`; ask Incedo the questions below | by 28 Nov |
| Stretch | Bring your own data | Only if M6 is done and M7 is on track |

### Open questions for Incedo (not yet answered)

1. What is the submission format, and what are the review criteria?
2. Is a live URL required, or is Docker plus a video acceptable?
3. Is a sales-analytics agent on synthetic data acceptable for Project 7?
4. Must the repo be public, and must AI-assistant use be disclosed?

---

## 8. How to run it

```bash
python -m venv .venv
.venv\Scripts\activate                 # Windows
pip install -r requirements-dev.txt -r requirements.txt
python -m data.generate                # builds data/sales.db
python -m pytest -q                    # the full test suite
python -m agent.run --no-llm "Why did North net revenue drop in Q3 2026?"
```

To use the LLM, copy `.env.example` to `.env` and add a free Groq key. **Keys go only in `.env`, which git ignores, never in `.env.example`.** Then:

```bash
python -m agent.run --check-llm
python -m agent.run "Why did North net revenue drop in Q3 2026?"
python -m eval.m4_acceptance
```
