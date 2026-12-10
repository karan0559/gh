# InsightPilot audit

**Date:** 5 Nov 2026. **Commit audited:** `9a0a5cb` on `master`, plus one untracked file (`MILESTONE_2_PROGRESS.md`).

**This is a record of the project before M2.** The data findings describe the old dataset, where D1 was P-17 and D4 was P-22. M2 changed the generator, so the current figures are in `README.md`. The findings also refer to the development brief by its original filename. [Archived development brief](https://github.com/karan0559/gh/blob/cbf8afe0cbc62b6ef00504304f9b0bddb69fb715/CLAUDE.md)

**Labels used here:**
- **CONFIRMED** means stated by Incedo, as quoted by Karan in the brief. I have not seen Incedo's original document.
- **MEASURED** means I ran it in this session.
- **INFERENCE** means my reasoning from evidence.
- **RECOMMENDATION** means my advice.

## 1. Bottom line

1. **The foundation is sound, but the project is about 10% built.** Only the data generator and a read-only DB helper exist. There is no agent, LLM call, metric tool or API.
2. **The planted root-cause story does not match the data, and the tests do not catch this.** All 35 tests pass, yet two of the four drivers are too small to matter and a third pushes net revenue the opposite way. Fix this before writing any evaluation, because the answer keys depend on it.
3. **The project is not on GitHub.** There is no remote, so CI has never run and the only copy is on this laptop. Submission on GitHub is CONFIRMED as a requirement.
4. **The scope in `CLAUDE.md` does not fit the time you have.** It is roughly 2 to 3 times too large (INFERENCE; see `docs/PLAN.md`).

**Verdict: ADJUST.** Keep the idea, fix the data story and cut the scope. Section 5 has the reasoning.

## 2. Phase 0: what I ran

All commands used `.venv` (Python 3.13.2).

| Check | Real result |
|---|---|
| `python -m pytest -q` | `35 passed in 15.75s` |
| `ruff check .` | `All checks passed!` |
| `ruff format --check .` | `14 files already formatted` |
| `git status --short` after the tests | Only `?? MILESTONE_2_PROGRESS.md`, so the tests changed nothing |
| `git remote -v` | **Empty: no remote** |
| `pip install --dry-run -r requirements.txt` | Resolves with no errors |
| `import pydantic` and `import sqlglot` in `.venv` | **Both fail with `ModuleNotFoundError`**: runtime dependencies are not installed |
| FTS5 in `.venv` | Works (SQLite 3.45.3) |
| Docker CLI | Installed (29.5.3). I did not test the daemon or build an image |
| GitHub Actions | **Never run**, and cannot run without a remote |

### What exists

| Area | Files | State |
|---|---|---|
| Data | `data/config.py`, `data/generate.py`, `data/schema.sql`, `data/ground_truth.json` | Works and is deterministic for seed 42 |
| Tools | `tools/db.py` | Read-only helper only |
| Tests | `tests/test_data_generation.py`, `tests/test_db.py`, `tests/conftest.py` | 35 tests, passing |
| CI | `.github/workflows/ci.yml` | Written, never run |
| Not present | `agent/`, `api/`, `guardrails/`, `eval/`, `enterprise_mock/`, `ui/`, `data/glossary/`, `tools/metrics.py`, `tools/sql_guard.py`, `tools/decompose.py`, `tools/calc.py`, `tools/glossary.py`, `Dockerfile`, `docker-compose.yml` | Missing |

### Your summary compared with the repo

Your summary was correct: Milestone 1 is done and Milestone 2 is next. Milestone 2 is only partly done, with 4 of its 11 tracked steps committed: configuration, generator safety, the DB helper and stronger tests. `MILESTONE_2_PROGRESS.md` is out of date, because it lists the stronger tests as remaining, and other files as uncommitted, when all are now committed.

## 3. The main finding: the planted story does not hold

The method was a fresh seed-42 database in a scratch folder, using the official net-revenue definition with global de-duplication. The North figures match `ground_truth.json` exactly: ₹197,253,705 falling to ₹176,900,408, or −10.32%.

### The North drop looks like normal seasonality (MEASURED)

| Region | QoQ Q2→Q3 2026 (net) | QoQ Q2→Q3 2025 (net) | YoY Q3 2025→2026 (net) |
|---|---|---|---|
| **North** | **−10.32%** | **−19.22%** | **−5.80%** |
| South | −10.75% | −6.62% | +3.02% |
| East | −16.57% | −12.18% | −4.48% |
| West | −10.06% | −16.59% | +4.60% |

Every region falls in Q3 in both years. North's 2026 drop is in the middle of its peers and smaller than its own drop in 2025, when no drivers existed. An honest analyst would not call the QoQ drop an anomaly.

### What each driver actually contributes (MEASURED)

North's net revenue moved by **−₹20.35M** from Q2 to Q3 2026. That breaks down as gross −₹48.88M, discounts +₹27.84M and refunds +₹0.68M.

| Driver | Story in `CLAUDE.md` | Measured effect | Share of the drop | Verdict |
|---|---|---|---|---|
| D1: P-17 stockout | Major driver | −₹0.32M | 1.6% | **Too small.** P-17 is ₹1,490 Apparel, and Electronics is 73% of North gross |
| D2: C-03 campaign ended | "Discounts and higher volume until 30 Jun" | **+₹27.84M** at constant volume | Opposite direction | **Backwards.** The generator has no volume uplift, so ending the discount raises net revenue |
| D3: CU-B001 churn | Major driver | −₹8.18M | 40% | **Real and material** |
| D4: P-22 returns spike | Major driver | −₹0.36M in refunds | 1.8% | **Too small.** Total North refunds actually fell QoQ |

These figures overlap slightly, because D3's Q2 revenue is already net of discounts, so they are not an additive bridge. The share figures are approximate.

**Supporting evidence:**
- **No campaign uplift (MEASURED).** North ran 27.8 orders/day with C-03 live in Q2 2026 and 28.5 orders/day without it in Q2 2025. Its share of orders was 35.2% against 36.0%.
- **Year-on-year result (MEASURED).** Excluding CU-B001, North's Q3 YoY change is **−0.23%**. D3 alone explains essentially the whole YoY gap, which is the strongest real signal in the dataset.
- **P-17 and P-22 are outranked (MEASURED).** They rank 13th and 14th of 30 products by gross decline. Electronics products that had nothing planted lead the list: P-21 fell ₹13.35M and P-06 fell ₹8.31M. That is seasonality plus noise, and it would outrank D1 and D4 in any honest `decompose_change`.
- **The South distractor is not specific to South (MEASURED).** `SOUTH_Q3_SEASONALITY_FACTOR` in `data/config.py` is defined but never used. South dips because every region dips.

### Why the tests did not catch it

The tests check that the planted facts exist, not that they matter:
- `test_d2_campaign_discount_ends_and_north_volume_drops` passes because of global seasonality, not because of the campaign.
- `test_north_drop_is_negative_and_significant` passes for the same reason.
- `test_south_distractor_q3_dip` would pass for any region.

### Why this matters (INFERENCE)

- **Root-cause evaluation would be unsound.** With the current data, either the agent reports D1, D2 and D4 as drivers and is wrong against the numbers, or it reports the truth and fails the "80% driver recall" target.
- **A reviewer can find this quickly.** One comparison with last year or with another region exposes it, and the project's main claim is that its numbers are verified.
- **The fix is cheap now and expensive later.** See `docs/PLAN.md`, milestone M2.

## 4. Phase 1: traceability matrix

"Effort left" is an estimate of your supervised time, not a measurement (RECOMMENDATION). Requirements are CONFIRMED from the statement you quoted.

| # | Requirement | Status | File-level evidence | Effort left |
|---|---|---|---|---|
| 1 | Interpret a business request | **Missing** | No `agent/`. No LLM dependency in `requirements.txt` | 1 h |
| 2 | Reason across multiple steps | **Missing** | No graph code | 2.5 h |
| 3 | Retrieve enterprise knowledge | **Missing** | No `data/glossary/` or `tools/glossary.py`. FTS5 confirmed available | 1.5 h |
| 4 | Invoke external tools and APIs | **Partial** | `tools/db.py` only. No metric, SQL, decomposition or mock tools | 5 h |
| 5 | Structured response | **Missing** | Pydantic is listed in `requirements.txt` but not installed or imported | 0.5 h |
| 6 | Human-in-the-loop approval | **Missing** | No approval code or API | 2 h |
| 7 | Hallucination checks | **Missing** | Only the test data exists: 5 injection notes in `orders.notes` | 1.5 h |
| 8 | Evaluation metrics | **Partial** | `data/ground_truth.json` exists but needs the section 3 fix. No `eval/` | 3.5 h |
| 9 | Failure handling | **Partial, very early** | `tools/db.py` handles a missing DB and blocks writes. No timeouts, retries or step limits | 1.5 h |
| 10 | Production-ready deployment | **Missing** | No Dockerfile or API. `ci.yml` has never run | 3 h |

Requirement 4's estimate includes the deterministic tools. Requirement 8's includes the data fix's knock-on work. The milestone totals in the plan are the figures to rely on.

## 5. Phase 2: critique and idea check

### Does the design satisfy the statement?

**On paper it covers all 10 requirements (INFERENCE).** The strongest part is the rule that the LLM never computes numbers, with every number traced to a tool call. Three requirements need closer scrutiny.

**"Retrieves enterprise knowledge": weak if it is only a definition lookup.**
- FTS5 keyword search over 8 to 10 documents is a defensible choice. The corpus is small, the terms are exact, it needs no embedding infrastructure, and you have already shown RAG elsewhere.
- The risk is not the retrieval method but relevance. If the agent looks up "net revenue", repeats it and moves on, a reviewer may see retrieval as decoration.
- The knowledge source should be three kinds of document: metric definitions, policies (data sharing, PII) and an analysis playbook.
- Retrieved content should visibly change what the agent does. Improvement 2 below does this.

**"Reasons across multiple steps": only real if results change the next step.**
- A fixed script of tool calls is a pipeline, not reasoning.
- The test I would apply: can you show a run where the next step depended on the previous result?
- The current data makes this hard, because a drill-down mostly finds noise. The data fix helps here too.

**"Production-ready": achievable only with an honest definition.**
- **Achievable:** timeouts, retries, idempotency, audit log, health checks, secrets in environment variables, Docker, CI, and a measured failure-injection rate.
- **Not achievable on free tiers:** durability and availability. Render's free tier has an ephemeral filesystem and spins down when idle (details in `docs/PLAN.md`), so pending approvals and the audit log would not survive a spin-down.
- **How to present it:** say this plainly in the README. Show crash recovery with Docker Compose and a named volume, and treat the live URL as an availability demo.

### Other risks found

| Severity | Finding | Evidence |
|---|---|---|
| High | No remote, no backup, CI never run | `git remote -v` is empty |
| High | LLM free-tier limits may not support a full evaluation run. See the plan's LLM section | Limits reported by third parties; not verified on an account |
| Medium | README's headline figures are wrong: it says ₹18.02M → ₹15.59M, −13.51%, while the truth file says ₹197.25M → ₹176.90M, −10.32% | `README.md`, `data/ground_truth.json`. `CLAUDE.md`'s sample response also says 13.5% |
| Medium | The DB stays in WAL mode, so a `mode=ro` open created `-shm` and `-wal` files beside it (MEASURED). INFERENCE: it could fail in a read-only container directory. `tests/test_db.py` misses this because its test DB is not in WAL mode | `data/generate.py:855`, `data/schema.sql:4` |
| Medium | 72.8% of orders (40,510 of 55,626) have an order region different from the customer's home region. Questions about "North customers" and "North orders" will give different answers, so the glossary must define region as the order's region | MEASURED |
| Low | Refunds are based on gross, so 652 returns exceed the discounted line value, by up to ₹4.30M in total. The upper bound exists because repeated products in one order can match twice | `data/generate.py:408` |
| Low | Return rate scales with `--scale` (`0.04 * scale`), so smaller datasets behave differently | `data/generate.py:404` |
| Low | Determinism test compares row counts and one figure, not contents | `tests/test_data_generation.py:455` |
| Low | Calling `generate()` with defaults overwrites the committed truth file, unlike the CLI | `data/generate.py:814` |
| Low | Stale text: "expect 22 passed" in the README and `CLAUDE.md`, "existing 17" in `CLAUDE.md`, "20 tests" in a test docstring, and the 8 Nov target for Milestone 3 | Various |
| Note | The metric layer must de-duplicate globally, then filter by region. Today's SQL de-duplicates inside the filter. Seed 42 has 0 affected refs (MEASURED), so the numbers are right, but other seeds may differ (INFERENCE) | `data/generate.py:654` |
| Note | `CLAUDE.md` section 11 lists the project number as unconfirmed, but your brief gives Project 7 as CONFIRMED. Update it after approval | `CLAUDE.md` |

### Improvements (two, as allowed)

**Improvement 1: Make the planted story true**
- **Strengthens:** evaluation metrics (8), hallucination checks (7), multi-step reasoning (2).
- **Extra cost:** 2 h.
- **What changes:**
  - Add a real C-03 volume uplift. Breakeven is 13.6% (1 ÷ 0.88 − 1), so it must be clearly above that, for example 25%, or ending the campaign still raises net revenue.
  - Move D1 and D4 to Electronics products so they are material.
  - Base refunds on the discounted line value.
  - Switch the finished DB out of WAL mode.
  - Add **materiality tests** that assert each driver's size and direction using raw SQL.
- **Risk:** the headline numbers change, and the result is more seed-dependent. Mitigated by keeping the dataset fixed at seed 42 and doing this before any evaluation case exists.
- **Rejected alternative:** keep the data and rewrite the answer key to "mostly seasonal, one churn". That costs less and is an interesting story, but D1 and D4 would stay below the noise, and the data could not test whether the agent finds several drivers.

**Improvement 2: Retrieval that changes the plan**
- **Strengthens:** enterprise knowledge (3), multi-step reasoning (2).
- **Extra cost:** 0.5 h.
- **What changes:**
  - Add an analysis playbook document, for example "Before attributing a revenue drop, compare with the same quarter last year and with peer regions."
  - The data-sharing policy document sets the permitted recipient domains, and the email approval check reads them.
  - Retrieval runs before planning, and its document IDs appear in the answer.
- **Evidence it works:** an eval case asking about South's Q3 dip, where following the playbook leads the agent to call it seasonal rather than an anomaly.
- **Risk:** low. The main trap is a document that states the answer, such as "CU-B001 churned", which would make the eval trivial. The rule: documents describe how to analyse, never the findings.

### Decision: ADJUST

**Decision rule (RECOMMENDATION):**
- **PIVOT** only if at least two statement requirements cannot be met by this design, or the existing work cannot be reused.
- **ADJUST** if the design can meet the statement but the plan or foundations need changing.
- **KEEP** only if the current plan fits the budget unchanged.

**Applying it:**
- **Not PIVOT.** All 10 requirements can be met. The generator, schema and tests can be reused after about 2 h of fixes. Any other domain would still need the same agent, guardrails and evaluation work, and would lose the existing data, so a pivot brings no gain.
- **Not KEEP.** The planted story is wrong, and the full plan (13 tools, 3 containers, Streamlit, SSE, JWT, 80 cases, ablations) does not fit the hours available.
- **So ADJUST:** apply the two improvements and the scope cuts listed in `docs/PLAN.md`.
