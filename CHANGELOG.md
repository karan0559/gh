# Changelog

All notable changes. Dates are 2026.

## [Unreleased]

### Fixed (4 Dec, found on the live site)
- "How many sales happened in October?" was refused on the dispatch data, because "sales" was always read as GMV and the simulation has no prices. A count ("how many", "number of", "count of" sales) is now read as the order count, and the answer says so.
- A month named without a year, such as "in october", was ignored, so the answer covered the whole window. It now uses the latest occurrence of that month in the data: Oct 2026 for dispatch, Oct 2017 for Olist. The answer states that assumption. "May" counts as a month only after a date word or another month, so "may I see" stays a verb.

### Fixed (3 Dec, found in a whole-project review)
- On the dispatch dataset, "Bengaluru dispatch" and "from Bengaluru to Pune" no longer ask for a destination or filter on the empty origin state (KA). "Shipments to Bengaluru" still asks for a real destination.
- An evaluator's pending approval now says that nothing is sent, because no approver can see the evaluator workspace.
- The `runs/final-verification/` scripts and summaries cited in `docs/FINAL_VERIFICATION.md` are now tracked. Traces stay local.

### Removed (3 Dec)
- Unused files: the NovaRetail driver-estimate script and its JSON, `scripts/dev.py`, two superseded archive notes and two overview images that no page loads. Details are in `PROJECT_HANDOFF.md`.

### Fixed (1 Dec, found in a code review)
- Imported CSVs now distinguish "May I see…" from dates such as "in may" and keep both periods in comparisons such as "May 2026 with October".
- An app-managed analytic tool step that uses the import-specific `destination` or `category` dimensions on Olist or dispatch data now returns a typed `dimension_unavailable` error with supported alternatives. The planner can use the error to replan.
- **Download report CSV** now reads single-figure results from `compute_metric.value`. The browser test covers a comparison export and a KPI export.
- The import warning said "including 0 duplicate order IDs" when there were none.

### Added (25 Nov to 1 Dec)
CSV imports with mapping and validation; the Bengaluru dispatch scenario; guest workspaces with signed browser sessions; the landing, scenario and try pages; threshold monitoring; CSV and PDF export; and optional delivery to one approved Resend inbox. Details and test evidence are in [PROJECT_HANDOFF.md](PROJECT_HANDOFF.md) and [docs/ENHANCEMENT_AUDIT.md](docs/ENHANCEMENT_AUDIT.md).

### Changed (24 Nov): the web page redesigned as an operations tool, frontend only
The APIs, agent, tools, verifier and approval logic are unchanged. The design brief records the interface states and measurements. The original commit holds the before and after screenshots. [UI brief](docs/UI_BRIEF.md) · [Redesign screenshots](https://github.com/karan0559/gh/tree/36ff05ab3630e0c4da26b993674085535c416fcf/docs/screenshots/redesign)
- **Look:** one neutral grey scale, one blue accent, status colours used only for status. Design tokens are defined once in `ui/app.css`. Dense tables with tabular numbers and units in the headers.
- **Evidence:** opens under the claim it supports, with a plain-language label, the result table, the SQL and its parameter values. This replaces the side drawer.
- **Progress:** a step list where each step reads Waiting, Running, Done, Failed or Retried, with each query as a sub-row.
- **Status banner:** says in plain language whether the answer is verified, held for review, blocked or has no data.
- **Approval card:** says what will happen and to whom, and asks for confirmation. Approve is disabled while the policy refuses the recipients. The card shows who decided and when, and the message ID.
- **States:** server unreachable (with a health poll), 429, 503 and run errors are handled. The API key prompt is now an accessible dialog instead of `window.prompt`.
- **Accessibility:** WCAG AA contrast, ARIA tabs with arrow keys, an `aria-live` region for progress, and focusable table regions. The final run had 0 axe violations across 37 screens, with no horizontal page scroll at 390px.
- **Tests:** `tests/test_ui_smoke.py` drives the installed Chrome with Playwright: ask, see the steps, open the evidence, approve, read the audit log. It includes an axe check. `playwright` and `axe-playwright-python` were added to `requirements-dev.txt` only.

### Changed (21 Nov): real data, on branch `real-data`
Incedo asked for a real dataset and a genuine business problem, so the agent moved from synthetic NovaRetail data
to the Olist Brazilian E-Commerce Public Dataset ([ADR 0007](docs/adr/0007-real-data.md),
[MIGRATION_PLAN.md](docs/MIGRATION_PLAN.md)).
- **Data:** a from-scratch loader that keeps every row and flags problems (16 decisions in `docs/DATA_DECISIONS.md`); a generated profile; four hypotheses tested with SQL before any feature was chosen (`docs/HYPOTHESES.md`, `docs/FINDINGS.md`).
- **Tools:** 12 delivery metrics defined once; `explain_rate_change` (mix and rate effects that must sum to the total) and `check_delivery_stage` (seller hand-over against transit) replace `decompose_change` and `check_evidence`. Review text and customer location fields are blocked.
- **Agent:** states, seller IDs, half-years and the data window in the regex pre-pass; a new fixed plan and templates; new prompts and glossary. Code adds the playbook's opening steps to LLM plans, and the rules decide when the model's intent cannot run.
- **Verifier:** seller IDs, month labels and star bands are not read as numbers. A figure written with decimals and two or more significant digits passes when it is correctly rounded (`-0.31` for -0.312); a coarser `-0.3` still fails.
- **Evaluation:** 30 new cases with expected values frozen from independent SQL over the raw tables before any run (`python -m eval.freeze`). Finding cases are scored only after a person verifies them. NovaRetail results and the LLM cache are archived in `eval/archive/`; the M4 acceptance check, built on the planted story, is retired.
- **Tests and CI:** tests run on a small synthetic dataset in the Olist format, so CI needs no real data; the Docker CI job builds from it. The image downloads the real data at build time with a Kaggle token.

## [1.0.1] - 18 Nov

### Fixed (17 Nov, found by clicking through the live site)
- No-LLM questions and approvals waited behind a slow LLM question, so the page looked stuck and approved emails were not sent for minutes. They now have their own workers, and a waiting LLM question says it is waiting.
- A wrong API key was saved anyway, so every later action failed. The key is now checked before it is saved, a rejected key is asked for again, and the role comes from the server, not from another tab.
- The number check rejected correctly rounded small amounts such as ₹0.55M for ₹554,338.
- With the LLM, South's seasonal dip was called "not seasonal". Code now runs and enforces the playbook's seasonality check in LLM root-cause runs.
- With the LLM, "Can I see customer emails?" got "I am not sure what is being asked". When the model says unknown and the rules are confident, the rules decide.
- The email subject repeated the original recipient even after an approver changed it.

### Changed
- Status notes in the docs brought up to date with the 11 Nov release and deploy.
- `docs/GUIDE.md`: one guide to starting, demonstrating and extending the project. The API reports version 1.0.0.
- mypy is clean (it had 23 errors across all packages) and is now a blocking CI job over every package. The fixes are type narrowing only, except one: `run_sql` now explicitly refuses a parse result that is not a SQL expression.

### Fixed
- Sharing a "drop", "fall" or "decline" analysis now runs the root-cause analysis and emails its findings, not just the KPI figure. Eval case share-01 passes with and without the LLM.

## [1.0.0] - 11 Nov

Tagged `v1.0.0`, deployed to Render and checked with the smoke test (21 of 21 required checks).

### Added
- Production-readiness batch (C0 to C8):
  - Decision records in `docs/adr/` and a threat model in `docs/THREAT_MODEL.md`.
  - A multi-stage container with a pinned base image.
  - CI jobs for coverage, pip-audit, gitleaks, a Docker build and mypy.
  - One request ID across the response, trace, audit rows and JSON logs, with per-request metrics and `/v1/stats`.
  - `/health` and `/ready`, and a startup that refuses an invalid configuration.
  - A `/v1` prefix, per-key rate limits, a body size limit and a same-origin rule.
  - `app.db` backup and restore.
  - A Locust load test, developer scripts, pre-commit hooks, `SECURITY.md` and `docs/RUNBOOK.md`.
- System prompts in `agent/prompt_files/`, with a `prompt_version` recorded in every trace (C10).
- The MIT License.
- A smoke test for a deployed service: `python -m eval.smoke --base URL`.
- The M6 baseline (1 of 32) and a full-LLM agent run (28 of 32).

### Changed
- The API lives under `/v1`. `/api` stays as an alias.
- The ASGI entry point is `api.asgi:app`, so importing `api.app` no longer builds an app.

### Fixed
- LLM answers crashed in the container because the cache folder was not writable (6 Nov).

## [0.7.0] - 6 Nov

M5 to M7: approval, audit and failure handling; the 32-case evaluation; Docker and the Render Blueprint.

## [0.4.0] - 6 Nov

M4 agent MVP, passing 18 of 18 acceptance checks with a real LLM, and the web frontend.

## [0.3.0] - 5 Nov

M2 and M3: the corrected data story, deterministic tools and the glossary.

## [0.1.0] - 5 Nov

M1: data generator, ground truth and tests.
