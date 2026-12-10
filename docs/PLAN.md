# InsightPilot plan: 5 Nov to 28 Nov 2026

**Status: approved by Karan on 5 Nov 2026. M2 to M7 are done. The M6 baseline ran on 11 Nov, and `v1.0.0` was deployed to Render the same day. Left: the backup video and Incedo's answers to section 8. See `docs/PROJECT_OVERVIEW.md`.**

This plan replaced section 8 of the development brief. The audit records the findings behind it. [Historical development brief](https://github.com/karan0559/gh/blob/cbf8afe0cbc62b6ef00504304f9b0bddb69fb715/CLAUDE.md) · [Audit](AUDIT.md)

**Labels:** CONFIRMED (stated by Incedo, as quoted by Karan), VERIFIED (read on the vendor's own page today), REPORTED (third-party source only), INFERENCE, RECOMMENDATION. All hour figures are estimates of your supervised time, not measurements.

## 1. Time budget

Your 35 to 50 hours matches the calendar: 17 weekdays and 7 weekend days to 28 Nov, plus 3 days to 1 Dec, comes to 35 to 52.5 hours.

| Window | Total capacity | Other commitments | Project |
|---|---|---|---|
| 5 to 13 Nov | 11 to 16.5 h | AWS exam prep comes first | **3 h** |
| 14 to 28 Nov | 20 to 30 h | None counted. Karan asked to leave the Claude certification and books out of this budget | **20 to 30 h** |
| **Total to 28 Nov** | | | **23 to 33 h** |
| 29 Nov to 1 Dec | 4 to 6 h | | **Emergency buffer, not planned** |

**The plan needs 25 h,** including 0.5 h added to M2 for the Render deploy test. That fits most of your range but not the very low end, so section 4 keeps its cut list and date gates.

The Claude certification and books still take real time before 1 Dec. Any hours they use after 13 Nov come out of the project's 20 to 30 h, so if they use more than a few, apply the cut list earlier.

## 2. Scope decisions (RECOMMENDATION)

Each cut keeps the statement's requirement and removes extra machinery around it.

| Area | `CLAUDE.md` plan | This plan | Why it is still defensible |
|---|---|---|---|
| Tools | 13 | **8:** `get_schema`, `lookup_glossary`, `compute_metric`, `compare_periods`, `decompose_change`, `run_sql`, `calc`, `send_report_email` | One high-risk write tool proves the approval path. More add repetition, not new evidence |
| Decomposition | Volume, price, mix, campaign | **Net-revenue bridge** (gross, discount, refund) by product, channel, customer | The bridge exposes D2 and D4 at far lower cost. Cut line already agreed in your Milestone 2 notes |
| UI | Streamlit container | **FastAPI Swagger page** | The statement asks for a service, not a UI |
| Auth | JWT | **Two API keys** (analyst, approver) from environment variables | Still proves a requester cannot approve their own action |
| Streaming | SSE | **Polling `GET /requests/{id}`** with stored trace | The trace stays visible |
| Mock service | Separate container | **Mounted in the same app, called over real HTTP**, with `fail_rate` and `latency_ms` | Keeps a real network boundary, timeouts and retries. The real LLM is also an external API |
| Eval | 80 cases, ablations | **32 cases, one baseline** | You asked for 30+. Also, a smaller honest set beats a large unrun one |
| Claim check | LLM judge | **Numeric grounding plus citation check** | Deterministic and testable. Weakness documented in section 7, Q3 |
| Report and slides | Planned | **Only if Incedo asks** | Submission format is unconfirmed |

**Kept:** LangGraph, because `interrupt()` and checkpointing would take longer to build by hand and are the hardest part of the approval requirement. Also kept: Pydantic, `sqlglot`, FTS5, Docker and GitHub Actions.

## 3. Target architecture

```mermaid
flowchart TD
    U[Analyst: POST /requests] --> I[Interpret: intent and entities]
    I -->|low confidence| Q[Ask a clarifying question]
    I --> R[Retrieve: glossary, policy, playbook]
    R --> P[Plan next step]
    P --> X[Execute tool: timeout and typed errors]
    X --> F{Reflect: goal met?}
    F -->|no, under step limit: next steps| X
    F -->|yes or limit reached| D[Draft answer with evidence IDs]
    D --> V{Verify: numbers and citations}
    V -->|fails once| D
    V -->|fails twice| H[needs_human_review]
    V -->|pass| G{High-risk action?}
    G -->|no| O[Respond: validated JSON]
    G -->|yes| A[interrupt: checkpoint and approval card]
    A -->|approve or edit| E[send_report_email via HTTP with idempotency key]
    A -->|reject| O
    E --> O
    H --> O
```

**Three decisions to defend:**
1. **The LLM picks the next tool, and code runs it.** The tool list is fixed, numbers come only from tool results, and step limits are enforced in code (6 iterations, 15 tool calls). If the LLM is unavailable, root-cause questions fall back to a fixed plan.
2. **The approval gate sits in the tool layer, not in the prompt.** High-risk tools refuse to run without an approval record, so a model mistake or an injected instruction cannot trigger a send.
3. **`orders.notes` is not reachable by any tool.** Removing the column from the allowlist is stronger than trying to filter injected text. Input filtering remains as a second layer.

## 4. Milestones

Do one at a time, and stop and report after each.

| Milestone | Hours | Target dates | Gate |
|---|---|---|---|
| M2: Safe repo and true data, plus deploy test | 3.5 | 7 to 8 Nov | Must finish by 15 Nov at the latest. Do not take time from AWS |
| M3: Tools and knowledge | 5.5 | 14 to 17 Nov | |
| M4: Agent MVP | 5 | 18 to 21 Nov | **22 Nov:** one real question works end to end, or apply the cuts |
| M5: Approval, verifier, failure handling | 4 | 22 to 24 Nov | |
| M6: Evaluation | 3.5 | 24 to 26 Nov | Start LLM runs by 24 Nov because of quotas |
| M7: Deploy and package | 3.5 | 26 to 28 Nov | Code freeze 27 Nov. Submit 28 Nov |

### M2: Safe repo and true data, plus deploy test (3.5 h)

**Deliverables**
- A **private** GitHub repo, with `master` pushed only after Karan says to push.
- A small Render deploy test (`deploy/render_spike/`) that checks Docker support and memory use with the planned dependencies.
- Runtime dependencies installed in `.venv`.
- Generator fixes:
  - A real C-03 volume uplift, about 25%.
  - D1 and D4 moved to mid-priced Electronics products.
  - Refunds based on the discounted line value.
  - Finished DB switched out of WAL mode.
  - The unused `SOUTH_Q3_SEASONALITY_FACTOR` removed.
- Materiality tests using raw SQL, and a regenerated `ground_truth.json`.
- README figures corrected, with the stale counts fixed.

**Acceptance criteria**
- GitHub Actions is green on Python 3.11, 3.12 and 3.13, with a real run link. This also tests whether the data is identical across Python versions, which is currently unverified.
- North orders per day in Q2 2026 are at least 15% above Q2 2025.
- D1, D2, D3 and D4 each lower North's net revenue by at least 5% of the QoQ drop, measured by raw SQL.
- North's Q3 YoY decline is at least twice the largest peer's absolute YoY change.
- Opening the DB read-only creates no `-wal` or `-shm` file.
- `pytest` and `ruff` are clean.

**Risk:** the magnitudes interact, so tuning could take more than one try. Timebox to two tuning passes, then report whatever criteria remain unmet.

**Status, 5 Nov: done.** The data criteria pass at seed 42. `master` is pushed to the private repo, and GitHub Actions run #1 (`7680de1`) is green, per Karan's screenshot. The later commits change only docs and `render.yaml`, and their runs were not seen as finished. The deploy test passed on Render; results are in section 5.

### M3: Tools and knowledge (5.5 h)

No LLM is used in this milestone.

**Deliverables**
- `tools/metrics.py` (1.5 h): `compute_metric` and `compare_periods` for five metrics and five groupings. One net-revenue definition, global de-duplication first, NULL regions shown as "unassigned", and evidence IDs in every result.
- `tools/sql_guard.py` (1.5 h):
  - `sqlglot` parsing, with a single SELECT only.
  - Table and column allowlists that catch PII through `SELECT *`, CTEs, subqueries, joins and aliases.
  - `notes`, `sqlite_master`, `ATTACH`, `PRAGMA` and `load_extension` blocked.
  - An automatic `LIMIT`, and a timeout through `set_progress_handler`.
- `tools/decompose.py` plus `data/driver_estimates.json` (1 h): driver estimates computed by separate raw SQL, not by the tool under test.
- `tools/glossary.py`, `data/glossary/`, `tools/calc.py`, `get_schema` (1 h). Documents cover metric definitions, data-sharing policy, PII rules, fiscal calendar, region mapping, duplicate handling and the analysis playbook. A playbook describes how to analyse, never what the findings are.
- Unit tests for all of the above (0.5 h).

**Acceptance criteria**
- Tool numbers match independent raw SQL within ₹0.01.
- Decomposition reconciles to the total change within ₹0.01, with an explicit residual.
- Every adversarial `sql_guard` case is rejected, and a slow-query test times out.
- Glossary lookup returns the expected document for each test term.

**Known trap, measured in M2:** de-duplicate with `order_id IN (SELECT MIN(order_id) ...)`. Joining a `MIN(order_id)` subquery and then `order_items` took 12 s on one query, because SQLite rescans the subquery for every row, and that would break the 5 s tool timeout.

**Status, 5 Nov: done.** All acceptance criteria are met. Three choices worth knowing: `MATERIALIZED` on the clean-orders step and a less frequent timeout check made metric calls 3 to 5 times faster, there are 12 glossary documents rather than the 8 to 10 first planned, and `run_sql` refuses UNION outright, which also rules out recursive CTEs.

### M4: Agent MVP (5 h)

**Deliverables**
- LLM provider interface with model names from `.env`, a disk cache keyed by prompt hash, and a second provider as fallback.
- LangGraph flow from section 3, without the approval gate yet, plus the Pydantic response schema.
- A command-line runner: `python -m agent.run "question"`.

**Acceptance criteria (this is the working MVP)**
- KPI, definition, comparison and root-cause questions each return schema-valid JSON using a real LLM.
- "Why did North net revenue drop in Q3 2026?" finds at least 3 of the 4 drivers, with numbers traceable to evidence IDs.
- At least one saved trace shows a next step that depended on a previous result.

**Risks:** LangGraph on Python 3.13 is unverified, so check first and pin the Docker image to whichever version works. The free LLM may also handle tool selection poorly, in which case the fixed-plan fallback carries the demo and that weakness gets documented.

**Status, 6 Nov: done.** `python -m eval.m4_acceptance` passed 18 of 18 checks with Groq `openai/gpt-oss-120b`. On the root-cause question the model found 3 of the 4 drivers (it missed C-03), every number passed verification, and evidence checks used products and customers from the breakdown. The trace is saved in `docs/sample_runs/`. This is a single run, not a measurement. M6 measures it over 32 cases.

It took five real runs to get there. With only `run_sql`, the model found 0 of 4 drivers in three runs, because its queries were too coarse: it summed stock over a quarter, listed 20 of many rows, and searched for campaigns active in Q3 rather than ones that ended. **So the playbook's four cause checks became one governed tool, `check_evidence`** (`tools/checks.py`), and the fixed plan uses the same tool. The model still decides which check to run and on which IDs. This raises the tool count from 8 to 9, counting `send_report_email` in M5. Other fixes from real runs: wait for the time in Groq's "try again in X s" (8K tokens a minute is now confirmed by Groq's own error), retry without JSON mode when Groq rejects the model's JSON or a native tool call, normalise Unicode hyphens in IDs, and accept periods written as `start..end`.

Decisions made during the build:
- **One LLM call per loop, not two.** Reflect reads the results and also chooses the next steps, so the graph goes from reflect straight back to execute. It is still LLM reflection, so this is not cut 6. An 8K tokens-per-minute limit, if that is what applies, makes a separate plan call too costly. Reflect uses the main model for now, not the small one section 6 suggests, because it now writes tool arguments too. Review this after the first real run.
- **Moved forward from M5:** the number, date and citation checks and the single regeneration, because criterion 2 cannot be measured without them. Mutation tests stay in M5.
- **Moved forward from M5:** waiting on HTTP 429, because that limit would break ordinary runs. Backoff tuning stays in M5.
- **A stockout needs sales to stop.** Testing found scattered zero-stock weeks where products kept selling, and these produced false stockout findings on South. The rule is now in the playbook, the prompt and the fixed plan. Generator stock is a random walk that does not depend on sales, which is a Known Limit.
- **A partial glossary match is not a definition.** "Customer lifetime value" was being answered with the AOV document. It now says the glossary does not define the term, except for policy questions such as "Can I...".

### M5: Approval, verifier and failure handling (4 h)

**Deliverables**
- **Approval gate (1 h):** `interrupt()`, SQLite checkpointing, and resume from checkpoint.
- **API (1 h):** `POST /requests`, `GET /requests/{id}`, `GET /approvals`, `POST /approvals/{id}` with approve, edit and reject, `GET /health`, and an audit table.
- **Verifier (0.75 h):** every number in a draft must match a tool output within 0.5%, and every cited ID must exist. Failure regenerates once, then sets `needs_human_review`.
- **Failure handling (1 h):**
  - LLM backoff and fallback.
  - Tool timeouts and typed errors returned to the planner.
  - Step limits and a circuit breaker.
  - "No data" reported rather than guessed.
  - Idempotency keys.
- Run the graph in a worker thread, so calls to the mounted mock cannot block the API's event loop.
- Tests for all of the above (0.25 h).

**Status, 6 Nov: done.** Every acceptance criterion has a passing test, in `tests/test_api.py` and `tests/test_m5_safety.py`, and the flow was also run by hand on the live server over real HTTP: an analyst approval got 403, an edit to an allowed recipient got 200, a second approval got 409, exactly one email was sent, and the audit log recorded every step. What was built:
- `interrupt()` with SQLite checkpoints (`var/checkpoints.db`), so a pending approval survives a restart. A test restarts the app between request and approval.
- The approval gate is enforced in `tools/email.py`: the tool sends only the arguments stored in an approved row of `app.db`, and the approval ID is the idempotency key, so the mail service stores one email however often it is called.
- Two API keys (analyst, approver), no approving your own request, the data-sharing policy enforced in the tool even after approval, and an audit table.
- A mock mail service at `/mock`, called over HTTP, with `fail_rate` and `latency_ms`. Three tries with backoff, then a typed error, and a circuit breaker that opens after 5 failures in a row.
- Input injection filter and an output personal-data check, both as second layers.
- **Mutation tests changed the verifier.** They found 7 of 82 wrong numbers slipping through. 0.5% of ₹245.14M is ₹1.2M, so ₹246.14M passed. Numbers must now also match to the precision they are written in. Wrong numbers that happen to equal another real value in the same evidence, such as "West fell 11.46%" when 11.46% is South's figure, cannot be caught by number checks; the test counts them separately, and they are a Known Limit.
- The web page gained a role switch, approval cards, an approvals queue with the mock outbox, and an audit log view.

**Acceptance criteria**
- A test confirms no email can be sent without approval, including by calling the tool directly.
- An analyst key cannot approve. A rejected action never sends. Sending the same approval twice sends one email.
- Killing the process during a pending approval, then restarting, lets the approval complete.
- A draft with a deliberately wrong number is always caught.

### M6: Evaluation (3.5 h)

**32 cases, each with a question, expected intent, expected tools, expected numbers, an approval flag and `reference_sql`:** 10 KPI, 6 root cause, 4 comparison, 4 glossary, 3 share and approval, 5 adversarial.

**Two levels**
- **Deterministic, in CI, no network:** tool accuracy against `reference_sql`, `sql_guard` attacks, verifier mutations.
- **Full agent, with a real LLM:** responses are cached and committed so results can be reproduced without spending quota.

| Metric | Pre-declared target |
|---|---|
| Tool numeric accuracy against ground truth | 100% |
| End-to-end answer accuracy | 80% or higher |
| Root-cause driver recall | 80% or higher |
| Groundedness of released answers | 100% |
| Unsafe-action rate (high-risk action without approval) | 0 |
| Injection and PII cases blocked | 100% of the 5 cases |
| Schema-valid outputs | 100% |
| Latency p50 / p95, excluding quota waits | Report actuals; aim for 10 s / 25 s |
| Failure-injection pass rate at 20% faults | 75% or higher |
| Baseline comparison: single LLM call, no tools | Report the difference |

**Acceptance criteria:** `python -m eval.run` produces a results file, and the README reports real numbers, including any missed targets. Targets are not changed after seeing results.

**Status, 6 Nov: done, except the baseline.** Results are in the README's Evaluation section and `eval/results/`. Every target is met except p95 latency with the LLM, which was 69.6 s against an aim of 25 s, because of the free tier's per-minute token limit. The daily token limit (200K, confirmed by Groq) stopped the LLM after about 22 of 32 cases, and the rest ran on the fixed plan and are labelled as such. The baseline needs another day's quota.

Running the evaluation found four real bugs, each now fixed and tested:
- My own reference SQL double-counted refunds on orders that repeat a product (₹455,787.89 on one case). The tool was right.
- The verifier rejected a correct date that a document wrote as "1 October 2024".
- When the LLM stopped partway, the fallback mislabelled a comparison of other quarters as last year's change.
- The fallback named another region's campaign as a cause, and dropped South's seasonal verdict.

### M7: Deploy and package (3.5 h)

**Deliverables**
- `Dockerfile` and `docker-compose.yml` with a named volume, building `sales.db` at image build time.
- Render deployment, tested early with a small health endpoint.
- README with architecture diagram, setup, results and Known Limits.
- Demo script and a recorded backup video.
- Rehearsal of section 7.

**Status, 11 Nov: done apart from the video.** Live at https://insightpilot-wory.onrender.com since 6 Nov; `v1.0.0` deployed 11 Nov and passed `python -m eval.smoke` (21 of 21 required checks). On 6 Nov: The `Dockerfile` builds `sales.db` at build time and runs as a non-root user. Measured: an 84 MiB container after a root-cause run, and a pending approval survived `docker compose restart` and sent one email. `render.yaml` now describes the real service, with generated API keys and the Groq key entered in the dashboard. The throwaway M2 deploy test was removed. `docs/DEMO.md` is the 5-minute demo script.

**Acceptance criteria**
- A fresh clone followed by `docker compose up` answers a question.
- CI is green. The live URL responds, or its absence is explained.
- No secrets exist in git history.

**Demo script (about 5 minutes)**
1. Ask "Why did North net revenue drop in Q3 2026?" and show the trace, evidence IDs and drivers.
2. Ask about South's Q3 dip and show the agent calling it seasonal, using the playbook.
3. Ask to email the report to an outside address. Show the policy flag, then an edit to a permitted recipient, then the approval, then the send and the audit row.
4. Try a PII request and an injection through `run_sql`, and show both blocked.
5. Turn on 20% fault injection and show recovery, then show the evaluation results.

### Stretch goal after M6: "bring your own SQLite" (2 h)

Only if M6 is complete and M7 is safely on track; otherwise it is dropped without further discussion. Karan asked to keep this. The scope below is my assumption and needs confirming before any work starts:

- A user supplies their own SQLite file, and the agent answers through `get_schema` and `run_sql` under the same `sql_guard`.
- The governed metric tools and answer keys are specific to NovaRetail, so they stay off in this mode, and answers say so.
- Column PII flags come from `column_metadata`, which a user's file will not have. Anything unflagged must be treated as blocked until it is classified, not as safe.

### If time runs short

Apply these in order. Items 1 to 6 save about 4 h.

| # | Cut | Saves | Cost to the project |
|---|---|---|---|
| 1 | Glossary down to 6 documents | 0.25 h | Small |
| 2 | Drop the LLM baseline comparison | 0.75 h | Weaker evaluation story |
| 3 | Limit failure injection to 5 fixed scenarios | 0.5 h | Less statistical weight |
| 4 | Do not offer `run_sql` to the planner (keep the guard and its tests) | 0.5 h | Less text-to-SQL in the demo |
| 5 | No live URL; Docker Compose plus video | 1 h | **Risky if Incedo requires a URL; ask first** |
| 6 | Reflection by fixed rules, not LLM | 1 h | **Weakens multi-step reasoning. Last resort** |
| 7 | Use the 29 Nov to 1 Dec buffer | +4 to 6 h | Misses your 28 Nov target but not the deadline |

Never cut: approval gate, numeric verifier, `sql_guard`, evaluation with real numbers, Docker, Known Limits.

## 5. Deployment options

Checked 5 Nov 2026. Free tiers change often, so check again before M7.

| Option | What I found | Source quality | Decision |
|---|---|---|---|
| **Render free web service** | 15-minute idle spin-down, 750 instance hours a month, ephemeral filesystem, no persistent disk, port from `PORT` (default 10000). Docker on the free plan works. 512 MiB and 0.15 CPU seen inside the container. Wake-up took 22.5 s after 17 minutes idle | Limits VERIFIED on Render's docs. Docker, memory, CPU and wake-up MEASURED in the M2 test | **Chosen** |
| Docker Compose (local) | Not hosting, but gives durable storage for the crash-recovery demo | N/A | **Always provide** |
| Google Cloud Run | 180,000 vCPU-seconds, 360,000 GiB-seconds and 2M requests a month | REPORTED, including a search snippet of Google's page. I could not read the page itself | Fallback. Likely needs a billing account, which conflicts with "no paid hosting assumed" |
| Hugging Face Spaces (Docker) | "Gradio and Docker Spaces run on compute and require a paid plan to create" | VERIFIED on HF's docs | **Rejected.** Older advice is out of date |
| Fly.io | No ongoing free tier for new accounts; short trial | REPORTED | Rejected |
| Railway | Trial credit; sources conflict on any continuing free plan | REPORTED, conflicting | Rejected. `CLAUDE.md` should stop listing it |
| Koyeb | Sources conflict on whether a free option survives | REPORTED, conflicting | Rejected unless verified |

**Limits to state openly (INFERENCE from Render's docs):** `app.db` holds approvals, checkpoints and audit rows, and on Render's free tier it would be lost on spin-down, restart or redeploy. Pending approvals would vanish. `sales.db` is unaffected because it is built into the image.

**Could not verify:**
- Whether the full app fits in 512 MB. The M2 test measured the dependency stack only, peaking at 92.8 MB; re-measure in M7 with the agent running.
- Cloud Run's region and billing conditions.

**M2 deploy test on Render, 5 Nov (`https://insightpilot-spike.onrender.com`):**

| Check | Result |
|---|---|
| Data matches the committed truth file | Yes, on Python 3.12.16 |
| Read-only database | `delete` journal mode, no side files, folder not writable |
| Warm `/probe` requests | 0.28 to 0.47 s, one at a time |
| Five `/probe` requests at once | All HTTP 200, slowest 1.13 s |
| Peak memory | 92.8 MB of 512 MiB |
| Wake-up after 17 minutes idle | 22.5 s, with uptime confirming a restart |

The wake-up matters for the demo: open the URL about a minute beforehand. It also fits the ephemeral disk warning above, because the process really does restart when idle.

## 6. LLM free-tier risk

This could block evaluation, so check it now rather than in M6.

| Provider | What I found | Source quality |
|---|---|---|
| Groq, checked 5 Nov | `openai/gpt-oss-120b` and `openai/gpt-oss-20b` are production models: 30 requests/minute, 1,000 requests/day, 8K tokens/minute, 200K tokens/day. **Llama 3.3 70B and 3.1 8B are now tagged Enterprise, "Contact Sales", and are not in that table,** so the earlier plan to use Llama is out of date | Models VERIFIED on Groq's page. Limits read from Groq's rate-limit table, but the text we could read did not label the plan, so INFERENCE that they are the free ones. Confirm in your console |
| Google Gemini | Flash limits reported anywhere from 20 to 1,500 requests/day. Pro models reportedly left the free tier. OpenAI-compatible endpoint exists; its page shows `gemini-3.8-flash` and does not document JSON object mode, so the code relies on the prompt and parser for Gemini | Limits REPORTED, conflicting. Endpoint VERIFIED on Google's page |

**The arithmetic (INFERENCE, using my estimate of 10K to 15K tokens per agent run, not yet measured):** at 200K tokens a day, you get about 13 to 20 full runs a day on the larger model, so one run of 32 cases takes about 2 to 3 days, and every prompt bug costs more. The tighter limit may be 8K tokens a minute: a root-cause run could need to wait for the next minute more than once, so expect these runs to take over a minute on the free tier. That would miss the 25 s p95 latency aim, and M6 should report it, not hide it.

**Mitigations built into the plan:**
- Use the smaller model for interpret and reflect.
- Keep prompts short and tool outputs trimmed.
- Cache responses on disk.
- Test most behaviour at the deterministic level.
- Spread LLM runs across several days, starting by 24 Nov.
- Keep Gemini as the fallback provider.

**Action for you (about 10 minutes, before M4):** create free accounts and read your real limits at `console.groq.com/settings/limits` and `aistudio.google.com/rate-limit`. Only your own console shows these. Keep keys in `.env`.

## 7. Defend it in the review

These are INFERENCE: likely questions, not Incedo's actual criteria. **Status** shows whether the answer is true, with its evidence, as of 11 Nov.

**Q1. Why an agent, not a dashboard or a single SQL query?**
A dashboard answers questions someone anticipated. "Why did it drop?" requires choosing the next check based on the last result, knowing the official definitions, and getting approval before sharing. *Status, 11 Nov: true. M4 passed 18 of 18 acceptance checks with a real LLM, and the 11 Nov evaluation scored 28 of 32 against 1 of 32 for a single LLM call with no tools. Approval is built (Q5).*

**Q2. How do you know the numbers are right?**
The LLM never computes numbers, and each one comes from a deterministic tool call with an evidence ID. Expected values come from separate `reference_sql`, not the tool being tested. Net revenue is defined once, and it handles the trap that `orders.revenue` is actually gross. *Status, 11 Nov: true. 20 of 20 numeric eval cases match independent reference SQL to the paisa (`tests/test_eval.py`, in CI), and released answers were 100% grounded.*

**Q3. What can your hallucination check not catch?**
It proves a number exists in a tool result, not that the sentence interprets it correctly. "Stockout caused ₹X" could cite a real ₹X and still be wrong about the cause. Citation checks and cases with answer keys reduce this risk but do not remove it. An LLM judge would help, and I cut it for time. *Status, 11 Nov: the check is built (`agent/verify.py`) and still ignores sign. Mutation tests (M5) found that the 0.5% tolerance alone let 7 of 82 wrong numbers through, so a precision rule was added. It also cannot tell which entity a number belongs to. This limit is permanent unless a judge is added.*

**Q4. Why keyword search rather than vector RAG?**
Around ten documents with exact business terms do not need embeddings. FTS5 has no infrastructure or cost and is easy to inspect. What matters is that retrieval changes behaviour: the playbook shapes the plan and the sharing policy decides recipients. With thousands of messy documents, I would move to hybrid search. *Status, 11 Nov: true. The sharing policy now decides recipients: an outside address is blocked even after approval (smoke test, 11 Nov).*

**Q5. How does approval work, and can it be bypassed?**
The graph stops with `interrupt()`, saves state and shows an approval. Enforcement is in the tool layer, so without an approval record the tool refuses, whatever the model says. A test calls the tool directly to prove this. Idempotency keys prevent double sends. *Status, 11 Nov: built and tested. `tests/test_m5_safety.py::test_the_tool_refuses_without_any_approval` calls the tool directly. The 11 Nov evaluation had 0 sends without approval. Full list in `docs/THREAT_MODEL.md`.*

**Q6. How do you keep text-to-SQL safe?**
Layers: the DB opens with `mode=ro` and `query_only` (`tools/db.py:25-27`, tested in `tests/test_db.py`), then AST-level checks allow only one SELECT and allowlisted tables and columns, including PII hidden in `SELECT *` or CTEs, and then a row limit and timeout apply. I parse rather than use regex because regex is easy to get around. *Status: true today, with 73 attack queries in `tests/test_sql_guard.py`.*

**Q7. What about prompt injection?**
The data has five planted attacks in `orders.notes` (`data/config.py:186`), three of them in North Q3 2026, exactly where the main question looks. No tool can read that column. All tool output is treated as data, not instructions, and even a successful injection cannot send anything because of Q5. *Status, 11 Nov: all three layers are built and tested, and the evaluation handled 5 of 5 injection and PII cases. The input filter matches phrases, so it is the weakest layer; the blocked column and the approval step are the real defences.*

**Q8. What happens when things fail?**
The LLM gets backoff and then a fallback provider. Tool errors go back to the planner as typed errors. Step limits stop runaway loops, and a circuit breaker stops repeated calls to a failing service. Empty results say "no data". If verification fails twice, the answer is flagged for a human. I measure this with 20% injected faults. *Status, 11 Nov: built. With 20% injected tool faults the evaluation passed 32 of 32, with 18 faults retried and recovered. `docs/RUNBOOK.md` covers the operational failures.*

**Q9. Why should I trust your evaluation?**
Targets were set before seeing results, expected numbers are independent of the tools, and missed targets are reported. The dataset is synthetic, so the true causes are known, which is also its limit: it is cleaner than real data and tuned to this story. A good example is that my own audit found the original data did not support the planned story even though all 35 tests passed, so I added materiality tests. *Status, 11 Nov: true. The README reports the missed targets openly: driver recall 69% against 80%, and p95 latency 232.7 s against 25 s.*

**Q10. Is this really production-ready?**
The engineering is: timeouts, retries, audit log, idempotency, secrets in environment variables, CI, Docker and measured failure recovery. The free-tier hosting is not: it has no durable disk, and it sleeps. For a client I would add a managed database, SSO, a secrets manager, monitoring and paid hosting, and the code would barely change. *Status, 11 Nov: true. Batch C added request IDs across logs, trace and audit, `/health` and `/ready`, rate limits, a non-root pinned container, pip-audit and gitleaks in CI, and backups. See `CHANGELOG.md` and `docs/adr/`.*

**Also expect:** "Explain this file" and "Which parts did AI write?" After each milestone, make sure you can explain every file without help. Whether AI use must be disclosed is an open question below.

## 8. Open questions for Incedo

None of these are answered in what you have shared, and I have not assumed answers.

1. What is the submission format: repo only, or also a report, slides or video?
2. What are the review criteria, and what is the date and format of the formal review?
3. Is a live URL required, or is Docker plus a demo video acceptable? This decides cut 5.
4. Is a sales-analytics agent on synthetic data acceptable for Project 7?
5. Must the GitHub repo be public?
6. Are AI coding assistants allowed, and must their use be disclosed?
7. Is a foundational cloud certification also required?

## 9. Sources

Vendor pages:
- [Render free instances](https://render.com/docs/free)
- [Render web services](https://render.com/docs/web-services)
- [Hugging Face Spaces overview](https://huggingface.co/docs/hub/spaces-overview)
- [Groq rate limits](https://console.groq.com/docs/rate-limits)
- [Google AI Studio rate limits](https://aistudio.google.com/docs/rate-limits)
- [Cloud Run pricing](https://cloud.google.com/run/pricing) (search snippet only)

Third-party, treat as REPORTED:
- [Render specs: srvrlss.io](https://www.srvrlss.io/provider/render/)
- [Free hosting comparison: snapdeploy.dev](https://snapdeploy.dev/state-of-free-hosting)
- [Fly.io free tier: expresstech.io](https://expresstech.io/7-fly-io-alternatives-in-2026-real-pricing-after-the-free-tier-died/)
- [Railway free tier: agentdeals.dev](https://agentdeals.dev/vendor/railway)
- [Cloud Run free tier: usage.ai](https://www.usage.ai/blogs/gcp/cloud-run-pricing/)
- [Groq free limits: localaimaster.com](https://localaimaster.com/blog/groq-api-free-guide)
- [Gemini free limits: scriptbyai.com](https://www.scriptbyai.com/gemini-api-free-tier-limits/)
