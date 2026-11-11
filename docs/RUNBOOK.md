# Runbook

Start with `GET /health` (is the process alive?) and `GET /ready` (which dependency is failing?). Every log line is JSON with a `request_id`, and the same ID is in the `X-Request-ID` response header, the trace and the audit rows.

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
4. After a push, deploy by hand: **Manual Deploy → Deploy latest commit**. Then run `python -m eval.smoke --base <url>`.
