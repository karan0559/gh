# InsightPilot project handoff

InsightPilot is a delivery analysis and exception-management application built for the Incedo agentic AI assignment. It turns a business question into a multi-step investigation, checks the answer against tool evidence, and requires a human decision before emailing a report.

## Try the project

- [Public overview](https://insightpilot-wory.onrender.com/overview)
- [Bengaluru dispatch investigation](https://insightpilot-wory.onrender.com/scenario)
- [Analyst and approver workspace](https://insightpilot-wory.onrender.com/)
- [Historical Olist comparison](https://insightpilot-wory.onrender.com/try)
- [Browser-only sales and delivery charts](https://insightpilot-wory.onrender.com/?dataset=upload)
- [Delivery CSV import and practice datasets](https://insightpilot-wory.onrender.com/?dataset=uploaded)
- [Source repository](https://github.com/karan0559/gh)

The last Render check identified `pre-final`, `a015399`, from matching public assets. The final branch remains local because the live Groq evaluation missed the release gate. After a reviewed revision is deployed, ask **“What was the late-delivery rate in October 2026?”** with **Fictional dispatch simulation** selected. **Download report CSV** should include **Oct 2026: 23.13%** in a **Period result** row. [Release checks and rollback](docs/FINAL_VERIFICATION.md)

## What works

| Capability | Implementation and verification |
| --- | --- |
| Datasets and demo | The public overview links to a guided Bengaluru scenario with 1,749 fictional dispatch orders, a historical comparison across 99,441 anonymized Olist orders, and the analyst workspace. Guests choose a role and can switch roles in their own browser workspace. |
| Browser-only analysis | Select a CSV to see sales or delivery metrics and a monthly chart. Sales exports can show revenue, profit and units from recognized columns. Delivery lateness requires promised and actual delivery dates. This mode keeps the file in the tab. |
| Workspace imports | Detects common delivery fields and date conventions, previews mappings, flags missing values and duplicate IDs, and saves normalized records scoped to the workspace. Saved datasets show a lateness trend. **Create practice dataset** generates 360 fictional shipments across six months in one step. |
| Agent workflow | LangGraph interprets business questions, retrieves definitions and guidance, runs governed SQL tools, and verifies the answer against evidence. LLM use requires a configured evaluator key and explicit opt-in. The evaluator gets an isolated workspace and a default cap of 15 analysis requests. Guests and ordinary workspace keys use the fixed playbook. |
| Investigations | Supports KPI questions, period comparisons, grouped trends, follow-ups, and lateness-change contributions when the fields are present. Users can inspect the workflow, queries, and evidence. Recommendations suggest what an operator should investigate next. |
| Reports and approvals | Verified runs offer charts, CSV export, and browser print or save as PDF. The approver can approve, reject, or edit recipients while preserving the verified text. Requests, decisions, and delivery outcomes appear in the audit log. |
| Storage and recovery | SQLite stores normalized data, requests, reports, approval decisions, audit entries, and delivery status. LangGraph saves workflow checkpoints. The local Docker Compose volume retains both databases. A saved decision that has yet to start can resume after a restart. |
| Monitoring | A private analyst can check two date ranges against a percentage-point threshold. A breach can create one investigation and approval per dataset, date pair, and recipient. The one-shot command supports a manual demo or an operating-system scheduler. |
| Delivery | Guest reports go to the demo outbox. A configured private workspace can send an approved report to one authorized Resend inbox. Tests cover provider retry and one outbox message under concurrent approvals. A real inbox receipt still needs verification. |
| Deployment | FastAPI serves the web app and health endpoints. Docker packages the app and database, GitHub Actions checks the code and container, and Render hosts the public demo. |

## Latest fixes and verification

- Fixed CSV downloads for single-figure answers. Chrome confirmed the exported values on the dispatch, Olist, and imported datasets.
- Improved date parsing in uploaded data so “May I see” stays a request and comparisons such as “May 2026 with October” retain both periods.
- Made built-in datasets return a clear tool error for import-only groupings, with supported alternatives the planner can use to retry. Cleaned up the import warning when there are zero duplicate IDs.
- The baseline passed **805 tests** and the app regression run passed **807**. Ruff and mypy passed. The frozen deterministic evaluation passed **15 of 15**. The full Groq run scored **10 of 15** with four failed verification checks across two cases and zero unsafe actions. The failures involved incomplete evidence IDs, omitted figures, and unsuccessful replanning. [Commands and traces](docs/FINAL_VERIFICATION.md)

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
- **Data integrations.** Imports are static CSV snapshots. A live delivery feed, automatic schedule configuration, or direct Excel import could reduce manual work. The current monitor runs from the CLI or an operating-system scheduler.
- **Reliability and safety.** An interrupted in-flight send requires checking the provider or outbox before creating another report. Labels from uploaded files can influence private-model analysis. Broader evaluation should measure those cases and verify qualitative findings. [Threat model](docs/THREAT_MODEL.md)

## Feedback requested

Which part of the walkthrough best demonstrates the Incedo assignment, and where would you want more evidence? What should we build or test next: real inbox and model validation, individual accounts and durable hosting, or an automated delivery feed? What real delivery question would you want InsightPilot to answer that the current version misses?
