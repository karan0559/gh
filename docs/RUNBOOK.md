# Runbook

Start with `GET /health` for liveness and `GET /ready` for readiness. Readiness checks the Olist analysis tables and
writable application storage. The `llm_key_configured` field reports provider configuration while the fixed plan
remains available. The `X-Request-ID` response header ties requests to JSON logs, traces and audit rows.

## Verify a Render deployment

1. Add the `kaggle.json` Secret File in the service's Environment settings. Confirm the analyst and approver keys are
   configured, then use **Manual Deploy → Deploy latest commit**. [Render build secrets](https://render.com/docs/docker-secrets)
2. Check that `GET /ready` returns 200 and open `/scenario` to confirm that the Bengaluru investigation is live.
   `/v1/config` lists the simulation's date range alongside the historical Olist range.
3. Run `python -m eval.smoke --base <url>` with `SMOKE_ANALYST_KEY` and `SMOKE_APPROVER_KEY` configured. Add
   `--llm` to also exercise a live-model response. This test creates requests, approval records and a mock email.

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
3. Choose **Use a workspace key**, enter the existing analyst key, and check for **Inbox delivery** by the
   **Prepare report** button. Prepare a report, switch to the private approver key, and confirm the destination.
4. Look for **Accepted by email provider** on the approval and check for the message in the configured inbox.
   Provider acceptance precedes delivery to the recipient. The approval ID is sent as the idempotency key on retries.
   [Resend idempotency](https://resend.com/docs/dashboard/emails/idempotency-keys)

Demo sessions and `marketplace.example` reports use the in-app outbox. Inbox delivery uses an exact destination
match. Changes to that destination apply at the time the report is released.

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
5. A run cut off by a restart is marked as an error. Ask the question again. Paused approvals survive restarts only where `var/` persists, which is not the case on Render's free tier.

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
