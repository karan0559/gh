# Runbook

Start with `GET /health` for liveness and `GET /ready` for readiness. Readiness checks the Olist analysis tables and
writable application storage. The `llm_key_configured` field reports provider configuration while the fixed plan
remains available. The `X-Request-ID` response header ties requests to JSON logs, traces and audit rows.

## Verify a Render deployment

1. Push the release commit to the branch connected to the existing Render service. Confirm `kaggle.json` is present
   under **Environment → Secret Files**, and that distinct analyst and approver keys are configured. The Kaggle
   credential is used by a temporary Docker build mount. Use **Manual Deploy → Deploy latest commit** and check the
   commit in the deploy event. [Render build secrets](https://render.com/docs/docker-secrets)
2. Check that `GET /ready` returns 200 and open `/scenario` to confirm the Bengaluru investigation. Open
   `/?dataset=uploaded` and complete the example import to verify this release. `/v1/config` lists the simulation and
   historical date ranges and reports whether a model is configured.
3. Run `python -m eval.smoke --base <url>` with `SMOKE_ANALYST_KEY` and `SMOKE_APPROVER_KEY` in the environment.
   The optional `--llm` flag also needs `SMOKE_EVALUATOR_KEY` from the configured evaluator workspace. The smoke test creates requests, approvals, and a mock email. [Capped evaluation and release gate](FINAL_VERIFICATION.md#manual-steps)

The existing free service can discard its filesystem on restart or scale-down. Persistent disks are unavailable for
free web services. Free PostgreSQL expires after 30 days. For this assignment use the Docker Compose volume to retain
workspace state locally, including the checkpoint database. [Render free services](https://render.com/docs/free)

## Send approved reports to a real inbox

1. Create a key with **Sending access** in [Resend API Keys](https://resend.com/api-keys). In the Render service,
   open **Environment → Environment Variables** and add these three entries.

   | Variable | First inbox test |
   |---|---|
   | `RESEND_API_KEY` | The sending key from Resend |
   | `INSIGHTPILOT_MAIL_FROM` | `onboarding@resend.dev` |
   | `INSIGHTPILOT_MAIL_TO` | The email address on the Resend account |

   For a different recipient, use a sender on a domain verified in Resend. [Resend test sender rules](https://resend.com/docs/knowledge-base/403-error-resend-dev-domain)
2. Apply all three entries together with **Save and deploy**. This applies the settings to the existing build.
   [Render environment settings](https://render.com/docs/configure-environment-variables)
3. Choose **Use a workspace key**, enter the existing analyst key, and check for **Real inbox** by the
   **Prepare report** button. Prepare a report, switch to the private approver key, and confirm the destination.
4. Look for **Accepted by email provider** on the approval and check for the message in the configured inbox.
   Use the provider message reference to find the delivery event in Resend, then verify a single copy in the inbox.
   Resend keeps the approval's idempotency key for 24 hours. InsightPilot also claims each approval in SQLite before
   sending. If a claim has no receipt, inspect the provider dashboard or demo outbox before preparing a replacement.
   [Resend idempotency](https://resend.com/docs/dashboard/emails/idempotency-keys) · [Provider delivery status](https://resend.com/docs/api-reference/emails/retrieve-email)

Demo reports use the in-app outbox. A proposal for the private inbox must match the configured recipient when
the approver decides and when the worker sends. To change delivery channels, prepare a new report.

## Check delivery exceptions

Use the private analyst key and open **Monitoring**. Choose a dataset, two ordered periods, and a percentage-point
threshold. With a recipient, a breach queues a report for approval. Omit the recipient for a comparison only.
You can run the same check from the CLI with a configuration file. The built-in dispatch example is:

```json
{
  "dataset": "dispatch",
  "earlier": {"start": "2026-09-01", "end": "2026-09-30"},
  "later": {"start": "2026-10-01", "end": "2026-10-31"},
  "threshold_pp": 5,
  "recipient": "ops@marketplace.example"
}
```

1. Save the configuration as `monitor.json`. Set `INSIGHTPILOT_ANALYST_KEY` in the environment of the process.
2. Run `python -m scripts.check_monitor --config monitor.json`. For another instance provide `--base` with its
   service URL. Record latency and failures in the normal application logs. Repeated checks for the same dataset,
   date ranges, and recipient return the existing request ID after a report is queued.
3. Open **Approvals** as the approver. Inspect the report and its evidence, then approve or reject it. For the demo
   recipient, inspect **Audit log → Demo outbox**. The `/v1/monitor/check` API accepts the same JSON request.

To check an import, set `dataset` to `uploaded` and include the saved `dataset_id`. List imports via `GET /v1/datasets`.
The periods are inclusive, ordered, and within the selected dataset's coverage. To schedule a recurring check,
run the same command with Windows Task Scheduler or `cron` against the durable local service. Update the date
ranges and data when a new export arrives. The hosted demonstration uses a manual trigger while the service is awake.

## Groq is down or rate-limited

**Signs:** answers are labelled `fixed_plan`; the trace says `LLM unavailable, using fixed plan`; a run takes minutes.

**What happens by itself:** the app waits out per-minute limits, up to 65 s each. If Groq stays unavailable or the daily limit is reached, it falls back to Gemini if configured, then to the fixed plan. Answers stay correct, with less flexible wording.

**Recover:**
1. Read Groq's message in the run's trace. A daily limit (200,000 tokens) resets on Groq's schedule, so wait.
2. For a demo, turn the LLM off in the page. The root cause takes about 12 s on the fixed plan.
3. To add a fallback, set `GEMINI_API_KEY` and the two `GEMINI_MODEL_*` variables, then restart.

## An approval is stuck

**Signs:** a request stays `awaiting_approval`, or `running` after a decision.

1. `GET /v1/approvals?status=pending` with the approver key. Approve or reject it there or in the Approvals view.
2. An approver cannot decide a request made with the approver key. Make the request with the analyst key.
3. `409` means it was already decided, so check `GET /v1/audit?request_id=...`.
4. If the email failed, the action shows `failed` with a reason. `circuit_open` clears after 30 s. `GET /v1/health` shows the circuit state.
5. On durable storage, a decision saved before its worker started is resumed on startup. If an in-flight send was
   interrupted, check the outbox or provider first. The app marks interrupted work as an error so an operator can
   check the outcome before creating another report. Free Render can discard `var/`.

## app.db is corrupt

**Signs:** `/ready` shows `"app_db_writable": false`, or logs show `sqlite3.DatabaseError`.

1. Stop the service.
2. Restore the latest backup. The current file is kept as `app.db.pre-restore`:
   `python -m scripts.backup_app_db restore --from backups/<file>.db --db var/app.db`
3. Start the service and check `/ready`.
4. With no backup, move `var/app.db` aside and restart. A new empty database is created, and history is lost.

Take backups with `python -m scripts.backup_app_db backup --db var/app.db --out backups/<file>.db`. It is safe while the service runs.

## Render is asleep

**Signs:** the first request takes 30 to 60 s; the page looks stuck.

1. This is normal on the free tier after 15 minutes idle. Open `/health` and wait.
2. Before a demo, open the site at least a minute early.
3. A wake-up is a restart, so `app.db` starts empty: earlier requests return 404, and pending approvals and audit rows are gone. Use Docker Compose when durability matters.
