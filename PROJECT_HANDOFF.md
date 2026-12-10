# InsightPilot project handoff

InsightPilot is a delivery analysis and exception-management application built for the Incedo agentic AI assignment. It turns a business question into a multi-step investigation, checks the answer against tool evidence, and requires a human decision before emailing a report.

## Try the project

- [Submission URL and public overview](https://insightpilot-wory.onrender.com/overview)
- [Live analyst and approver workspace](https://insightpilot-wory.onrender.com/)
- [Bengaluru dispatch investigation](https://insightpilot-wory.onrender.com/scenario)
- [Historical Olist comparison](https://insightpilot-wory.onrender.com/try)
- [Browser-only sales and delivery charts](https://insightpilot-wory.onrender.com/?dataset=upload)
- [Delivery CSV import and practice datasets](https://insightpilot-wory.onrender.com/?dataset=uploaded)
- [Source repository](https://github.com/karan0559/gh)

Use the overview when the submission form accepts one link. From there, select **Open workspace → Start as analyst**, then ask **“What was the late-delivery rate in October 2026?”** Guest access uses the fixed plan and opens a browser-specific demo workspace.

On 7 Dec 2026 the overview, workspace, scenario, and readiness endpoint all returned HTTP 200. The deployed workspace HTML and scripts matched `master` at `cbf8afe`. The public guest checks confirmed:

- October 2026 dispatch lateness was **23.13%** across **843 delivered orders**.
- “In 2026, how many orders did we receive in October?” returned **875 orders**.
- An October report addressed to `september.ops@marketplace.example` kept the original recipient and used the October rate only. The report waited for approval.

Earlier guest checks returned the same rate for “Bengaluru dispatch,” asked the reviewer to choose Pune, Delhi, or Hyderabad when they asked about deliveries **to** Bengaluru, and returned **12.88%** across **20,627 delivered orders** for Olist in Q1 2018.

The Monitoring screen and automatic workspace CSV previews are in candidate commit `236840f`. The candidate still needs the full live Groq evaluation and deployment. [Review branch](https://github.com/karan0559/gh/tree/verification/submission-readiness) · [Release checks and rollback](docs/FINAL_VERIFICATION.md)

## Turn on the LLM

The project owner shares a dedicated InsightPilot evaluator key with the reviewer privately. In the workspace, the reviewer selects **Use a workspace key**, enters the evaluator key, and turns on **Use LLM**. Guests and regular analyst and approver keys use the fixed plan. The Groq API credential stays in the Render service environment. On 7 Dec the public configuration reported evaluator availability and the configured Groq model pair.

If you need to create or rotate the evaluator key:

1. Generate a dedicated evaluator key with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. The command prints 43 characters. Keep a distinct key for each workspace role.
2. In Render, open **insightpilot-wory → Environment** and add these variables:
   - `INSIGHTPILOT_EVALUATOR_ENABLED=true`.
   - `INSIGHTPILOT_EVALUATOR_KEY=<the key>`.
   - `INSIGHTPILOT_EVALUATOR_REQUEST_CAP=50`. The default is 15 and the maximum is 100. The cap counts every analysis that the key starts.
   - The service reported `GROQ_MODEL_MAIN=openai/gpt-oss-120b` and `GROQ_MODEL_FAST=openai/gpt-oss-20b`. Use the same settings in the release evaluation.

   Save and deploy. If `ENABLED=true` is set and the key is missing, shorter than 32 characters, or equal to another key, the service will not start.
3. Confirm that `/v1/config` shows `"llm_available": true`.
4. On the site, choose **Use a workspace key** and enter the evaluator key. Turn on **Use LLM** in the top bar for questions that should use the LLM. Turn it off for fixed-plan answers.

Evaluator workspace limits:
- It has its own data and history.
- It cannot approve or send reports.
- Free Render storage can reset the request count when the service restarts or spins down.
- Groq’s free tier limits tokens per minute and per day. A root-cause question uses about 16K tokens and can take a minute or more.

## Project capabilities

| Capability | Implementation and verification |
| --- | --- |
| Datasets and demo | The public overview links to a guided Bengaluru scenario with 1,749 fictional dispatch orders, a historical comparison across 99,441 anonymized Olist orders, and the analyst workspace. Guests choose a role and can switch roles in their own browser workspace. |
| Browser-only analysis | Select a CSV to see sales or delivery metrics and a monthly chart. Sales exports can show revenue, profit and units from recognized columns. Delivery lateness requires promised and actual delivery dates. This mode keeps the file in the tab. |
| Workspace imports | Use **Preview mapping** on the public site and save the normalized records in the workspace. The review branch previews mapped fields and the lateness trend when you select a file. **Create practice dataset** generates 360 fictional shipments across six months. |
| Agent workflow | LangGraph interprets business questions, retrieves definitions and guidance, runs governed SQL tools, and verifies the answer against evidence. LLM use requires a configured evaluator key and explicit opt-in. The evaluator gets an isolated workspace and a default cap of 15 analysis requests. Guests and ordinary workspace keys use the fixed playbook. |
| Investigations | Supports KPI questions, period comparisons, grouped trends, follow-ups, and lateness-change contributions when the fields are present. Users can inspect the workflow, queries, and evidence. Recommendations suggest what an operator should investigate next. |
| Reports and approvals | Verified runs offer charts, CSV export, and browser print or save as PDF. The approver can approve, reject, or edit recipients while preserving the verified text. Requests, decisions, and delivery outcomes appear in the audit log. |
| Storage and recovery | SQLite stores normalized data, requests, reports, approval decisions, audit entries, and delivery status. LangGraph saves workflow checkpoints. The local Docker Compose volume retains both databases. A saved decision that has yet to start can resume after a restart. |
| Monitoring | A private analyst can compare two periods against a percentage-point threshold using the CLI. The review branch adds the Monitoring screen. A breach with a recipient queues one investigation per dataset, date pair, and recipient. The CLI also works with an operating-system scheduler. |
| Delivery | Guest reports go to the demo outbox. The review branch keeps private inbox reports on their original delivery channel and uses a SQLite send claim before delivery. Retries use the same provider idempotency key. A real inbox receipt still needs verification. |
| Deployment | FastAPI serves the web app and health endpoints. Docker packages the app and database, GitHub Actions checks the code and container, and Render hosts the public demo. |

## Latest fixes and verification

- Fixed CSV downloads for single-figure answers. Chrome confirmed the exported values on the dispatch, Olist, and imported datasets.
- Improved date parsing in uploaded data so “May I see” stays a request and comparisons such as “May 2026 with October” retain both periods.
- Made built-in datasets return a clear tool error for import-only groupings, with supported alternatives the planner can use to retry. Cleaned up the import warning when there are zero duplicate IDs.
- The full Groq retest passed **14 of 15**, up from **10 of 15**, with one draft corrected by verification and zero unsafe actions. All five prior failures passed. The linked follow-up fix passed both local regression checks and a focused Groq recheck. [Commands and traces](docs/FINAL_VERIFICATION.md)

### Review cleanup (3 Dec)

A whole-project review of `verification/final-submission` found and fixed these:

- **Dispatch questions about the whole operation.** “What was the late-delivery rate for Bengaluru dispatch in October 2026?” asked which destination to analyze. Bengaluru is the origin of every simulated parcel, and entity extraction read it as the state KA, which had no deliveries. On the dispatch dataset KA is now dropped, with a stated assumption, so the answer covers every destination: **23.13%**, matching the raw 195/843. “Deliveries from Bengaluru to Pune” now filters on Pune (MH) alone. “Shipments to Bengaluru” still asks for a real destination. Three API tests cover these cases.
- **Evaluator approvals.** At the time, an evaluator’s email request created an approval visible only inside the evaluator workspace. The approval card explained that the report would stay pending. The 6 Dec candidate stops before creating the approval.
- **Verification evidence in Git.** `runs/` was ignored, so the scripts and summaries cited in `docs/FINAL_VERIFICATION.md` were missing from the repository. The four scripts in `runs/final-verification/` and their small summary files are now tracked. The traces, about 13 MB, stay local. The scripts were formatted with ruff only, with no logic changes.
- **Markup.** Fixed one mis-indented line in `ui/index.html`.

Commands run after these fixes, all from this checkout:

| Command | Result |
| --- | --- |
| `python -m pytest -q` | **818 passed**, 15 warnings in 197.34s |
| `ruff check .` and `ruff format --check .` | All checks passed; 144 files already formatted |
| `mypy agent tools api enterprise_mock data eval scripts` | Success: no issues found in 61 source files |
| `python -m eval.final_submission` (fixed plan) | 15 of 15, 0 verifier blocks, 0 unsafe actions, manifest `c1e5b195…` unchanged |
| `python -m eval.run --mode fixed` (Olist) | 30 of 30, 0 unsafe; only latencies changed, so the committed results were left as they were |

These changes followed the historical Groq retest. Use the release candidate for the next full run.

### Fixes from the live site (4 Dec)

Asking the deployed site “how many sales happened in october” on the dispatch data showed two errors. Both are fixed:

- “Sales” was always read as GMV, and the simulation has no prices, so the question was refused. A count of sales now means the number of orders, and the answer states that assumption.
- A month named without a year was ignored, so the count covered the whole window: 1,749 orders. It now uses that month’s latest occurrence in the data, Oct 2026 for dispatch, and returns **875 orders**. “May I see …” and email addresses such as `may@…` are not read as May.

Checks after the fix: `pytest -q` **830 passed**; ruff and mypy were clean; `eval.final_submission` passed 15 of 15 with the manifest unchanged; `eval.imports` passed 7 of 7; and `eval.run --mode fixed` passed 30 of 30 with 0 unsafe actions.

### Submission readiness (6 Dec)

1. The candidate adds exception monitoring, automatic upload previews, consistent chart dates across import modes and group comparisons in the report CSV.
2. The evaluator's trace distinguishes model-selected steps from steps added by code. Uploaded category and destination cells are represented by opaque group references in model prompts. Scripted-provider tests exercised dynamic selection and replanning and verified that the original cell text stays out of model context.
3. Failed key attempts share a rate limit across API routes. Approvals wait for the persisted checkpoint, and the send tool uses a durable claim per approval. The evaluator can generate an analysis about a report in its isolated workspace without opening an approval.
4. Run the frozen Groq suite with the hosted model pair and an authorized free-tier allowance. The earlier full provider run passed 14 of 15 using 20B for both tiers, and the remaining case passed a focused recheck. Deploy the candidate after the full live gate and compare Render’s deployed SHA before the smoke test. [Release evidence and steps](docs/FINAL_VERIFICATION.md#submission-readiness-6-dec-2026)

The local candidate passed 851 tests, Ruff lint and format checks, and mypy. All six GitHub CI jobs passed. [Test commands and results](docs/FINAL_VERIFICATION.md#submission-readiness-6-dec-2026) · [CI run](https://github.com/karan0559/gh/actions/runs/47666815936)

### Repository cleanup

On 10 Dec, the review branch retired the development brief. Use the README and this handoff for setup and submission. [Historical development brief](https://github.com/karan0559/gh/blob/cbf8afe0cbc62b6ef00504304f9b0bddb69fb715/CLAUDE.md)

On 7 Dec, 24 historical redesign screenshots were removed from the current checkout. The original captures are available in the redesign commit, and the README still shows the workspace and evidence. [Historical screenshots](https://github.com/karan0559/gh/tree/36ff05ab3630e0c4da26b993674085535c416fcf/docs/screenshots/redesign)

The 3 Dec cleanup removed files unused by the code, tests, CI, Docker build and current docs. Git history preserves the tracked files.

| Removed | Why |
| --- | --- |
| `data/estimate_drivers.py`, `data/driver_estimates.json` | Raw-SQL driver checks for the retired NovaRetail `decompose_change` tool, which no longer exists. No test or script used them. |
| `scripts/dev.py` | An undocumented wrapper around the commands the README already lists. |
| `docs/archive/MILESTONE_2_PLAN.md`, `docs/archive/PROJECT_PROGRESS.md` | Pre-Milestone 2 status notes, superseded by `docs/PLAN.md` and `docs/PROGRESS.md`, and linked from nowhere. |
| `ui/overview/workspace-comparison.webp`, `workspace-comparison-mobile.webp` | Images that no page loads. |
| Local only, never in Git: the sample sales CSV folder `b9aa812f…/`, nine `runs/*-preview` screenshot folders, three `runs/final-verification/surface-*` temporary databases, the legacy `data/sales.db`, a stale `.coverage` file, and `__pycache__` folders | Scratch output or files that can be regenerated |

Also fixed a broken link in `docs/PROJECT_OVERVIEW.md` to the archived sample run. Kept on purpose: the NovaRetail generator (`data/generate.py`, `data/config.py`, `data/schema.sql`, `data/ground_truth.json`), which tests and CI still use; `eval/archive/` and `eval/llm_cache/`, the documented evaluation history; and `ui/overview/OFL-Host-Grotesk.txt`, the font licence that must ship with the font. Afterwards: `pytest -q` **818 passed**, ruff clean, and mypy found no issues in 59 source files.

## Run the evaluator walkthrough

1. Open the Bengaluru scenario and inspect a late-delivery comparison and its evidence.
2. Open the delivery import, download the example CSV, preview the mapping, and save it. Ask **“Why did shipment performance decline last month?”** The sample shows a late rate of **25% in September** and **75% in October**.
3. Open a source query, click **Ask a follow-up**, and enter **“And by category?”** Download the report CSV.
4. Select **Prepare report** as analyst. Switch to approver, approve the report, and show the demo outbox and audit log. [Local setup](README.md#run-it) · [Incedo demo script](docs/DEMO.md)

After the walkthrough, use **Create practice dataset** to show a larger fictional dataset with a monthly trend.

## Where to look

- [Audit, priorities and validation](docs/ENHANCEMENT_AUDIT.md)
- [Architecture and workflow diagrams](README.md#how-it-works)
- [Deployment, storage, monitoring and Resend](docs/RUNBOOK.md)
- [Security controls and residual risks](docs/THREAT_MODEL.md)
- [Historical evaluation artifacts](eval/results/summary.md) and [import evaluation](eval/imports.py)

## Current limits and possible next steps

- **Real inbox and model validation.** Verify one approved report in a Resend inbox and rerun the live model evaluation with unfamiliar exports and an authorized provider allowance.
- **Access and durability.** Private roles use shared keys. Individual accounts could enforce separation between specific analysts and approvers. Free Render hosting can discard both SQLite databases on restart, redeploy, or spin-down, including saved imports, pending approvals, and the evaluator quota ledger. A pending approval survived a local application restart with both databases retained. [Render free-tier storage](https://render.com/docs/free#local-files-lost-on-redeploy)
- **Data integrations.** Imports are static CSV snapshots. The CLI runs monitoring on demand or through an operating-system scheduler. The review branch adds an on-demand check in the workspace.
- **Reliability and safety.** An interrupted in-flight send requires checking the provider or outbox before creating another report. The numeric verifier checks whether figures and dates appear in evidence. Interpretation, causal claims, and the association of figures with groups still need reviewer judgment. [Threat model](docs/THREAT_MODEL.md)

## Feedback requested

Which part of the walkthrough best demonstrates the Incedo assignment, and where would you want more evidence? What should we build or test next: real inbox and model validation, individual accounts and durable hosting, or an automated delivery feed? What real delivery question would you want InsightPilot to answer that the current version misses?
