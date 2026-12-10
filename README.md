# InsightPilot

InsightPilot answers questions about delivery performance. Ask where delays increased, inspect the query behind the answer, and prepare a report for someone to review. I built it for the Incedo North Stars agentic AI assignment.

[Project overview](https://insightpilot-wory.onrender.com/overview) · [Open the live workspace](https://insightpilot-wory.onrender.com/) · [Start with a guided incident](https://insightpilot-wory.onrender.com/scenario)

## Try a delivery investigation

1. Open the live workspace and choose **Start as analyst**. Guest access needs no account or API key.
2. Leave the data source on **Fictional dispatch simulation**. Ask **“Compare the late-delivery rate in September 2026 and October 2026.”** The demo shows **10.25%** for September and **23.13%** for October, an increase of **12.88 percentage points**.
3. Open **View source query** under the chart to see the source table, SQL, and parameters. **Steps** shows how the answer was produced. Use **Download report CSV** to keep the result.
4. Select **Prepare report**. Switch to **Approver**, open **Approvals**, and review the draft and recipient. Approving it creates a record in the **Demo outbox** and adds the decision to the **Audit log**.

![The live InsightPilot workspace comparing September and October late-delivery rates](docs/screenshots/answer.png)

[Live overview screenshot](docs/screenshots/overview.png) · [Analysis workspace](docs/screenshots/workspace.png) · [Source query](docs/screenshots/evidence.png) · [Approval screen](docs/screenshots/approvals.png)

## Data you can use

| Data source | What it is useful for |
| --- | --- |
| **Fictional dispatch simulation** | A short investigation with 1,749 orders from Bengaluru to Pune, Delhi, and Hyderabad. The October rate comes from 195 late deliveries out of 843 delivered orders. |
| **Historical Olist orders** | Compare delivery rates, sellers, states, freight, and reviews in the Olist dataset. The source contains 99,441 anonymized marketplace orders. The workspace uses January 2017 through August 2018. [Open the historical comparison](https://insightpilot-wory.onrender.com/try) |
| **Uploaded delivery CSV** | Import a delivery file into the workspace, check the mapping, and ask questions about your own periods, destinations, or categories. |
| **Browser-only CSV** | Chart delivery or sales data directly in the browser. This mode keeps the file in the tab. [Open browser-only analysis](https://insightpilot-wory.onrender.com/?dataset=upload) |

### Analyze a delivery CSV

1. Open **Uploaded delivery CSV · agent analysis**, start as an analyst, and choose **Import a new CSV**. Download the example CSV if you want to try the import first.
2. Choose your UTF-8 file and click **Preview mapping**. A delivery import needs an order ID, a promised delivery date, and an actual delivery date column. Leave the actual date blank for open orders. The workspace accepts up to 1 MB and 10,000 orders.
3. Save the dataset. Ask **“Why did shipment performance decline last month?”** The sample import gives **25%** late in September and **75%** in October. Use **Ask a follow-up** and enter **“And by category?”** to keep the previous investigation's scope.

Workspace preview sends the file for validation. Saving keeps the mapped delivery fields in the workspace. **Delete dataset** removes those saved records. Earlier reports and audit entries are retained.

## How it works

1. FastAPI accepts the question and checks access to the selected workspace and dataset.
2. A LangGraph workflow identifies the metric, dates, and groups. It retrieves definitions and operating guidance from the project's glossary.
3. The workflow selects analytical tools and runs read-only SQL over the selected dataset. It can revise a plan when a query fails or needs more evidence.
4. The answer carries findings, assumptions, and references to source results. The verifier checks numbers, dates, and citations before the report can move to approval.
5. A report request pauses for a human decision. SQLite holds the approval and workflow state. The send tool checks the approved content and uses the approval ID to prevent duplicate delivery on retries.

The public demo uses a fixed analysis plan. An evaluator can enter a key issued by the project owner through **Use a workspace key** and turn on **Use LLM**. That path lets the configured model select and revise tool calls. Metric calculations still run in the analytical tools. [Evaluator setup](PROJECT_HANDOFF.md#turn-on-the-llm)

A private analyst can use the monitoring command to compare two periods and queue an investigation when the late-delivery rate crosses a threshold. The report enters the same approval queue. [Monitoring setup](docs/RUNBOOK.md#check-delivery-exceptions)

| Code | Responsibility |
| --- | --- |
| [Web workspace](ui/) and [API](api/app.py) | Question entry, chart and evidence views, workspace access, approvals, and audit log |
| [Workflow](agent/graph.py) and [glossary](data/glossary/) | Interpretation, retrieval, planning, retries, and report preparation |
| [Analytical tools](tools/) and [verifier](agent/verify.py) | Read-only queries, metric calculations, and evidence checks |
| [Workspace store](agent/store.py) and [mail tool](tools/email.py) | SQLite state, approval decisions, and delivery |

## Run it

### Python with the historical dataset

Create a virtual environment with `python -m venv .venv`. Activate it with `.\.venv\Scripts\Activate.ps1` in Windows PowerShell or `source .venv/bin/activate` on macOS or Linux. Put the nine Olist CSVs from Kaggle in `dataset/`.

```sh
python -m pip install -r requirements.txt -r requirements-dev.txt
python scripts/load_real_data.py
python -m api
```

Open [the local workspace](http://127.0.0.1:8000). Run `python -m pytest -q` for the test suite, which uses a fixture and needs no Kaggle download.

### Docker with the test dataset

```sh
docker build --build-arg DATASET_SOURCE=fixture -t insightpilot:fixture .
docker run --rm -p 127.0.0.1:8000:8000 -v insightpilot-fixture-var:/app/var insightpilot:fixture
```

This image uses fictional Olist-format records. The Bengaluru simulation and CSV import work in the fixture build. The named volume retains workspace and checkpoint data across container replacements. For Render deployment and optional inbox delivery, use the runbook. [Operations runbook](docs/RUNBOOK.md)

## Evaluation and limits

Expected figures are frozen from independent SQL before evaluation. Recorded fixed-plan runs passed **30/30** Olist cases, **7/7** CSV import cases, and **15/15** submission cases. The Olist fault-injection run scored **29/30**. The latest complete Groq submission run scored **14/15** on an earlier revision, and the remaining follow-up passed separately. The current hosted model pair still needs a full scored rerun. [Evaluation artifacts](eval/results/summary.md) · [Verification record](docs/FINAL_VERIFICATION.md)

- Delivery records show where and when a rate changed. An operational cause such as carrier capacity or weather needs additional evidence.
- The verifier can check whether figures appear in the cited evidence. Reviewers still need to check how the answer interprets those figures.
- The public demo records email in its outbox. Confirming delivery to a real inbox requires a configured private workspace.
- The hosted demo uses Render Free. Workspace uploads and approval state can disappear when the service restarts or sleeps. [Render storage limits](https://render.com/docs/free#local-files-lost-on-redeploy)

## Data attribution

The historical data is the Olist Brazilian E-Commerce Public Dataset by Olist, licensed CC BY-NC-SA 4.0. Derived data uses the same license. The application code is MIT-licensed. [Olist dataset](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce) · [Code license](LICENSE)
