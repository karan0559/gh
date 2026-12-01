# InsightPilot project handoff

InsightPilot is the delivery intelligence and exception-management application built for the Incedo agentic AI assignment. It turns a business question into a bounded investigation, checks its answer against tool evidence, and requires a human decision before releasing a report.

## Try the project

- [Public overview](https://insightpilot-wory.onrender.com/overview)
- [Bengaluru dispatch investigation](https://insightpilot-wory.onrender.com/scenario)
- [Analyst and approver workspace](https://insightpilot-wory.onrender.com/)
- [Historical Olist comparison](https://insightpilot-wory.onrender.com/try)
- [Source repository](https://github.com/karan0559/gh)

The CSV-to-agent, export, and monitoring features were validated locally. After deploying this revision to the existing Render service, open `/?dataset=uploaded` to verify the release. [Render verification](docs/RUNBOOK.md#verify-a-render-deployment)

## What works

| Capability | Implementation and verification |
| --- | --- |
| First visit | The guided scenario uses 1,749 fictional Bengaluru dispatch orders. Guests can switch roles within their own browser workspace. Historical analysis uses 99,441 anonymized Olist orders. |
| CSV ingestion | Workspace delivery imports detect common fields and date conventions, report validation issues, and show a monthly trend after saving. **Create practice dataset** generates and saves fictional shipments without a file. **Analyze a CSV in this browser** shows sales or delivery charts on the device. |
| Agent workflow | LangGraph retrieves guidance, plans and executes governed tools, reflects, drafts, and verifies claims against evidence. A configured private model can replan within limits. Guests use the fixed playbook. The scripted-provider test exercised replanning after a denied tool step. |
| Investigations | Imported data supports KPI questions, period and segment comparisons, grouped trends, and lateness-change contributions when the relevant fields exist. Evidence links explain where the change occurred. Recommendations suggest what an operator should verify next. |
| Reports | Verified runs offer charts, downloadable CSV, browser print or save to PDF, and follow-up questions. Reports submitted for delivery include the evidence references and enter the approval queue. |
| Approval | The approver can approve, reject, or edit recipients without altering the verified text. The decision and job state commit together. Saved decisions recover after restart on durable storage, and a concurrent-decision test produced one outbox message. |
| Storage | The workspace database holds normalized data, requests, reports, decisions, audit rows, and email status. The LangGraph checkpoint database holds workflow state. A named local Compose volume retains both across restarts. |
| Monitoring | A private analyst can check two date ranges against a percentage-point threshold. A breach can create one investigation and approval per dataset, date pair, and recipient. The one-shot command supports a manual demo or an operating-system scheduler. |
| Delivery | Public visitors use the demo outbox. Private workspaces support one approved real inbox via Resend. The integration has simulated-provider coverage. Live receipt still requires an inbox test. |

## Run the evaluator walkthrough

Start locally from a real Olist database or the fixture Docker build. Open `/?dataset=uploaded`, download the sample,
preview its mapping, and save it. Run “Why did shipment performance decline last month?” September was **25%** late
and October was **75%** late. Open the source query, follow up by category, export the report, and use **Prepare report**
to demonstrate the analyst, approver and outbox flow. [Setup](README.md#run-it) · [Incedo demo script](docs/DEMO.md)

## Where to look

- [Audit, priorities and validation](docs/ENHANCEMENT_AUDIT.md)
- [Architecture and workflow diagrams](README.md#how-it-works)
- [Deployment, storage, monitoring and Resend](docs/RUNBOOK.md)
- [Security controls and residual risks](docs/THREAT_MODEL.md)
- [Historical evaluation artifacts](eval/results/summary.md) and [import evaluation](eval/imports.py)

## Remaining work

- **Render durability.** The present free instance can discard both SQLite databases when it sleeps or restarts. Use the local Compose volume to demonstrate restart recovery. No paid service was provisioned.
- **Live validation.** Run the opt-in evaluation with an authorized no-cost provider allowance and verify one approved report in a Resend test inbox before claiming external delivery. Historical evaluations predate this change.
- **Operational scope.** Private roles use shared keys. Imported files are static snapshots. Operators configure a manual or operating-system schedule and supply new data. There is no native Excel import or workbook export, live delivery feed, forecasting, or dataset version history.
- **Recovery scope.** A saved decision that has yet to start resumes on startup if the database remains. An interrupted in-flight send requires checking the outbox or provider before creating another report.

Which should the next iteration prioritize: individual workspace accounts, a live delivery feed, or a larger model evaluation with unfamiliar exports?
