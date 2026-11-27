# Enhancement audit

The baseline was `8e0e9c9`. The full local suite passed **792 tests** before implementation. Render answered the readiness check and served the older overview without the CSV link. Repository evidence included the assignment plan, handoff, evaluation outputs, application code, Docker and Compose configuration, and CI.

| Area | Verified baseline finding | Priority |
| --- | --- | --- |
| Uploads | The browser computed delivery metrics from fixed CSV headers. The request schema and worker accepted only the historical and simulation datasets. There was no server-side mapping, storage, ownership, or agent path for imports. | P0 |
| Agent | The private LangGraph path already interprets, plans, calls typed tools, reflects, verifies, and pauses for approval. The public path uses rules. Runs start with an isolated question. When a model stops early or becomes unavailable, the deterministic recovery does not cover every comparison or KPI path. | P0 |
| Storage | SQLite already holds request results, decisions, audit, and checkpoints and survives container replacement with the Compose volume. Render free instances can discard those files. Startup marks running work interrupted, including decisions interrupted around asynchronous resumption. | P0 |
| Approval | Backend role checks, scoped requests, one-shot updates, and the mail-side gate are implemented. Report text editing was restricted for live inbox sends only. There is a gap between recording the decision and dispatching the resume worker. Shared role credentials provide role separation without individual identity. | P0 |
| Email | The integration validates and restricts recipients, retries with an idempotency key, and stores provider acceptance. Provider acceptance has no verified inbox receipt on record. Live sender configuration belongs to the operator. | P0 |
| Security and reliability | Read-only SQL, parser checks, a SQLite authorizer, scoped cookies, body limits, a same-origin rule, and tool budgets exist. Imports need a narrow tool contract, ownership, normalization, limits, and explicit consent to send file data to the service. Request errors and audit entries require particular care with uploaded data. | P0 |
| Evaluation | The historical evaluation recorded 30/30 fixed, 29/30 with deliberate tool failures, and 9/12 for a live-model subset. Three qualitative findings are pending. Reports need separate fixed, simulated-provider, and live-provider labels. | P0 |
| UI, investigations, and exports | Charts for period comparisons, evidence, approval views, responsive layouts, and browser accessibility checks exist. Saved or imported investigations, operational anomaly checks, file exports, and monitoring were absent from the main workflow. | P1 |
| Render | The Docker image builds a historical database, the app has readiness and CI, and the free Blueprint uses manual deployments. Persistent disks require a paid web service, and the free PostgreSQL instance expires. Long-running scheduling cannot rely on an idle web instance. [Render free services](https://render.com/docs/free) | P0/P1 |

## Implementation order

1. Catalog and normalize CSVs with explicit mapping, workspace-owned metadata, deletion, and bounded preview. Preserve the browser-only option.
2. Route normalized imports through the current LangGraph flow and governed SQL tools. Add capability checks, follow-up context, and model fallback coverage.
3. Harden approval and verify restart behavior against durable local storage. Verify the optional inbox transport without making a live send.
4. Add exception monitoring, evidence-backed charts, export, and UI improvements where the earlier work supports them. Record implemented and deferred items with test evidence.

## Release status

| Work | Status |
| --- | --- |
| Flexible ingestion and LangGraph analysis | Implemented and tested locally. Includes data quality checks, optional groupings, a bounded tool contract, scoped follow-ups, and fixed-plan fallback. |
| Approval and recovery | Implemented and tested locally. Recipient-only edits preserve the approved text. Recovery covers a saved, unclaimed approval decision when both databases persist. Interrupted in-flight execution requires review. |
| Email | The Resend request has escaped HTML and a plain-text equivalent, a restricted recipient, an approval gate, and idempotent retry. The provider-backed test uses an HTTP simulator. Receipt in a real inbox remains unverified. |
| Monitor and exports | Implemented and tested locally. The CLI queues a threshold-breach report for approval. Verified results show period or grouped charts and can be exported to CSV or saved as PDF through the browser. |
| Hosting | At the time of the audit, `/ready` and `/overview` returned HTTP 200 on the existing Render service and the public HTML lacked the workspace import link. The fixture image for this revision built and ran locally without credentials as a non-root user. |
| Deferred | Durable free hosting, full workflow replay after unknown delivery, individual identities, direct XLSX support, live feed scheduling, statistical anomaly detection and forecasting. |

## Evaluation results

| Evaluation | Outcome |
| --- | --- |
| Baseline regression suite | 792 passed before implementation. |
| Enhanced regression suite | 799 passed. The 15 warnings were Starlette test-client timeout deprecations. The last mobile import refinement was also checked with targeted browser, prompt and inbox tests. Ruff lint and format checks and mypy passed. |
| Olist fixed playbook rerun | 30 of 30 passed. Six of six adversarial cases handled, zero unsafe actions, all released answers passed automated evidence checks. Local p50 / p95 was 0.48 / 4.68 seconds. |
| Olist fault injection rerun | 29 of 30 passed, 14 retries and zero unsafe actions. The `rc-03` review-score comparison returned no data after retries. |
| Uploaded sample, fixed playbook | 7 of 7 passed. The cases cover counts, period comparisons, contributions, grouped trends, and unavailable metrics. Zero LLM tokens. First local p50 / p95 was 0.12 / 0.14 seconds. |
| Scripted model | The fake provider chose an unavailable metric and then successfully replanned after the denial. The evidence verified 75% late in the October sample. This covers workflow behavior with a controlled provider response. |
| Live model | No fresh provider calls were made for this change. Earlier results remain in the separate historical report. Three qualitative finding checks on those historical cases still need review. [Historical evaluation](../eval/results/summary.md) |

Manual review of the sample found four delivered orders in each month, one late in September and three late in
October. The fifth October order has no delivery date. October's three late orders were all in North, and the
destination contribution query supports reviewing North first. The available fields cannot establish a carrier or
dispatch cause. The sample is small and illustrates the workflow.

Chromium checks covered the import and report at 390 and 1440 pixels, chart values, evidence access, a report CSV
download, and the browser print action. The narrow preview scrolls within its table region. The fixture container
passed readiness running as `app`. A manual CLI check against the container queued one investigation, the repeated
check returned the same request ID, and the outbox stayed empty before human approval.

Across the existing application, `/v1/stats`, structured request logs, and the run's tool trace expose completion,
fallback, latency, tool calls and retries, token use, a configured cost estimate, and verification results.
Monitor outcomes, report decisions, and delivery responses are recorded in audit. Text verification and manual
review remain important for qualitative claims.
