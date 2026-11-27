# InsightPilot project handoff

InsightPilot is a delivery-operations assistant built for the agentic AI workflow assignment. It interprets a business question, retrieves delivery guidance, runs governed data tools, and returns a structured answer with evidence. Sharing a report requires a human decision.

## Try the project

- [Public overview](https://insightpilot-wory.onrender.com/overview)
- [Bengaluru dispatch investigation](https://insightpilot-wory.onrender.com/scenario)
- [Analyst and approver workspace](https://insightpilot-wory.onrender.com/)
- [Historical Olist comparison](https://insightpilot-wory.onrender.com/try)
- [Source repository](https://github.com/karan0559/gh)

The hosted project includes the Bengaluru simulation, historical analysis, and approval workflow. The revised overview and delivery CSV analysis become available at the public URL when the release that contains them is deployed on Render.

## What we built

| Area | What works |
| --- | --- |
| Guided investigation | The Bengaluru simulation contains 1,749 fictional dispatch orders for Pune, Delhi, and Hyderabad. Visitors can compare September and October 2026 and inspect the steps and source queries. |
| Historical comparison | The Olist dataset contains 99,441 anonymized marketplace orders. Visitors can compare historical periods and regions, then take the comparison into the workspace. |
| Workspace | The analyst can ask questions and inspect findings, workflow steps, and queries. Guest roles are scoped to the browser session. Private roles use workspace keys. |
| Orchestration | LangGraph coordinates interpretation, knowledge retrieval, a tool plan, tool execution, answer drafting, evidence checks, and any approval pause. The public demo uses a fixed playbook. The configured private workspace can also use a language model. |
| Knowledge and evidence | The workflow retrieves definitions, the analysis playbook, and sharing guidance. Read-only SQL tools compute the figures. Verification checks numbers, dates, and citations against tool results. |
| Approval and delivery | An analyst proposes a report. An approver can review, approve, edit recipients, or reject it. The audit log records the decision. Demo messages appear in the outbox. A configured private deployment can send to one approved real inbox via Resend. |
| Failure handling | Tools retry eligible failures. Mail sends use an approval ID as an idempotency key. The workflow can fall back to its fixed playbook or return no data when evidence is unavailable. |
| Deployment | FastAPI serves the app and readiness checks. Docker packages the service. GitHub CI runs tests, linting, type checks, and container checks. Render hosts the public demo. |

## Analyze a delivery CSV

Choose **Data source → Upload a delivery CSV** in the workspace. You can use the sample immediately, download the template, or select your own file.

- Required columns are `order_id`, `promised_date`, and `delivered_date`. Add `destination` to compare locations.
- The file must be UTF-8 CSV with one row per order, up to 5 MB and 10,000 orders. Dates use `YYYY-MM-DD`. A blank delivery date means the delivery outcome is unknown.
- The view calculates the number of orders, delivered orders, late deliveries, late rate, and an optional destination breakdown. Delivery on the promised date counts as on time. The late-rate denominator includes delivered orders only.
- The file and results stay in the browser tab. This mode produces a statistical summary. The agent's natural-language questions, approval workflow, and email are available for the built-in datasets.

## What remains

The current working copy passed all 792 automated tests. Browser checks covered CSV calculations, validation,
keyboard-accessible controls, and the results layout at desktop and phone widths.

- **Live inbox verification.** The approval and retry behavior was tested with a simulated provider. Real delivery requires a Resend sending key, sender, and recipient in Render, followed by a private approval and a check of the destination inbox. [Inbox setup](docs/RUNBOOK.md#send-approved-reports-to-a-real-inbox)
- **Durable hosted history.** The current Render service can lose reports, approvals, and audit entries on a restart. A persistent volume or durable database is needed for operational use. [Operations runbook](docs/RUNBOOK.md)
- **Evaluation.** The latest historical evaluation passed 30 of 30 fixed-plan cases and 29 of 30 with injected failures. One case returned no data after exhausting its retries. Three qualitative findings still need manual review. [Evaluation report](eval/results/summary.md)

## What should we build next?

I would start with **column mapping**, so visitors can choose which columns in an existing export hold the order ID, promised date, delivered date, and destination. That removes the need to rename headers. Then we can test the import against a few representative exports.

Would it be more valuable to build flexible imports, let private users ask the agent questions about uploaded data, or schedule a delivery-exception report that waits for human approval?
