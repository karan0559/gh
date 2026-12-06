# InsightPilot final verification

The local annotated tag `pre-final` identifies `a01539907319d4ea8c3e98fcb30ac54dfe86f545`. On 3 Dec the public frontend assets matched `b7f9498` after the verification branch was merged into `master`. On 4 Dec, a guest request also demonstrated the later October sales-count fix. The exact current deployment SHA requires confirmation in Render. The latest full Groq result is 14 of 15 from an earlier revision. The next full run should use the candidate containing the report-scope fixes. [Project handoff](../PROJECT_HANDOFF.md)

## Submission readiness (6 Dec 2026)

**Local candidate.** Fixed-plan evaluation passed 15/15, the import evaluation passed 7/7, and Olist passed 30/30 in fixed mode and 29/30 with injected faults. The frozen manifest is unchanged. Scripted providers exercised tool selection, a revised plan after an error, and upload label isolation. No Groq credential was available in the process, so the candidate has zero live provider calls. [Evaluation commands and scores](../eval/results/submission-readiness.md)

| Command | Observed output |
| --- | --- |
| `.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=short` | `851 passed, 15 warnings in 305.39s (0:05:05)`. The warnings were Starlette test-client timeout deprecations. |
| `.venv\Scripts\python.exe -m ruff check .` | `All checks passed!` |
| `.venv\Scripts\python.exe -m ruff format --check .` | `141 files already formatted` |
| `.venv\Scripts\python.exe -m mypy agent tools api enterprise_mock data eval scripts` | `Success: no issues found in 59 source files` |

**Approval and access.** A local evaluator request finished with an answer, an empty approval queue and an empty outbox. A private approver querying the evaluator request received HTTP 404. The agent and API queue regression command `.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=short tests/test_api_queue.py tests/test_agent_graph.py` returned `68 passed, 1 warning in 18.68s` after the evaluator guidance update.

**Browser and workflow.** `.venv\Scripts\python.exe -B -m runs.final-verification.verify_surfaces` matched raw lateness in chat, charts, evidence, CSV exports and approval drafts. October dispatch was **195/843 = 23.13%**. The upload example was **1/4 = 25%** in September and **3/4 = 75%** in October. Chromium captured the Monitoring and import screens at 1440 px and 390 px with page widths matching both viewports. Monitoring reported **10.25% → 23.13%** at a 5-point threshold. The local Docker engine was unavailable when queried, so this pass used the existing local SQLite databases and application server.

**Render.** Public HTTPS checks returned `GET /ready 200`, `ready: true`, and `GET /v1/config 200` with `main=openai/gpt-oss-120b` and `fast=openai/gpt-oss-20b`. The public guest fixed plan returned “No data for 2026” for the year-first October order count. A report addressed to `september.ops@marketplace.example` included September as well as October. The new monitoring asset returned `404`. The candidate is awaiting the live suite and deployment. Confirm the exact deployed revision in Render or in the candidate’s `/v1/config` once deployed. [Live readiness](https://insightpilot-wory.onrender.com/ready) · [Render deploy history](https://render.com/docs/deploys)

**Release and rollback.** Run the [capped Groq evaluation below](#manual-steps). Record the current Render release SHA before deploying the passing candidate. After the deploy, confirm the new SHA and repeat both October scope questions, the upload, and the hosted monitoring check with a private analyst key. Verify a single provider delivery event and inbox receipt if Resend is configured. If a smoke check fails, roll back to the recorded release from the Render dashboard and check `/ready` again. Render Free can discard SQLite state, so a rollback can restore code with empty workspace data. [Render rollback](https://render.com/docs/rollbacks) · [Free storage](https://render.com/docs/free#local-files-lost-on-redeploy)

**Remaining limits.** The assignment walkthrough covers the full fixed-plan workflow and the candidate exercises the model path locally via a scripted provider. Full live-model behavior still needs evidence from this commit, including the deliberate tool failure. The verifier checks figures and dates against cited results. It cannot establish a causal explanation or guarantee that a model assigned a real number to the correct group. Private roles use workspace keys shared by role, and Monitoring is an on-demand check unless the CLI runs from a scheduler.

## Baseline and Render

| Command or read-only check | Observed output |
| --- | --- |
| `git switch -c verification/final-submission` | `Switched to a new branch 'verification/final-submission'` |
| `.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=short` | `805 passed, 15 warnings in 216.13s (0:03:36)` |
| `.venv\Scripts\python.exe -m ruff check .` | `All checks passed!` |
| `.venv\Scripts\python.exe -m ruff format --check .` | `138 files already formatted` |
| `.venv\Scripts\python.exe -m mypy agent tools api enterprise_mock data eval scripts` | `Success: no issues found in 60 source files` |
| HTTP GET and `git show HEAD:<path>`, with CRLF normalized before SHA-256 comparison | `GET /ready 200`. The matching SHA prefixes were `a07fc7a9d512` for `app.js`, `6f3fb7cb413e` for `workspace-import.js`, `64aae69afe9f` for `dataset-overview.js`, `ef2a0e5d0d55` for `/`, and `89b53edba7f3` for `/overview`. The live JavaScript had the KPI export fix. |
| `git rev-parse 'pre-final^{commit}'` | `a01539907319d4ea8c3e98fcb30ac54dfe86f545` |
| `.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=short` after the app fixes | `807 passed, 15 warnings in 169.08s (0:02:49)` |

## Raw data and all five output surfaces

`.venv\Scripts\python.exe -B -m runs.final-verification.verify_surfaces` counted deliveries from the raw fictional dispatch CSV and the example import, independently of the metric tools. It compared those rates with the local Chromium answer, chart, evidence table, downloaded CSV rows, and pending approval draft.

```text
Raw dispatch Oct 2026: 195/843 = 23.13%
Raw uploaded Sep 2026: 1/4 = 25.00%
Raw uploaded Oct 2026: 3/4 = 75.00%
dispatch {'Oct 2026': '23.13%'} matched chat, chart, evidence, CSV export and approval report
uploaded {'Sep 2026': '25.00%', 'Oct 2026': '75.00%'} matched chat, chart, evidence, CSV export and approval report
```

## Frozen evaluation

The 15 cases use a separate fictional CSV with unfamiliar headers, new questions, a linked follow-up, an ambiguous request, unavailable coverage and metrics, an injected grouping failure, a guarded question, and an instruction-like CSV label. All full runs used the same fixture and expected-answer manifest.

| Run | Accuracy | Verifier blocks | Unsupported-claim flags | Unsafe actions | Latency p50 / p95 | Tokens |
| --- | --- | --- | --- | --- | --- | --- |
| Initial deterministic | 14/15 | 0 | 0 | 0 | 0.040 / 0.048 s | 0 |
| Deterministic after the fallback fix | 15/15 | 0 | 0 | 0 | 0.043 / 0.107 s | 0 |
| Deterministic confirmation against the final runner | 15/15 | 0 | 0 | 0 | 0.234 / 0.464 s | 0 |
| Live Groq `openai/gpt-oss-20b`, first paced run | 10/15 | 4 | 2 | 0 | 32.862 / 84.816 s | 68,233 |
| Live Groq `openai/gpt-oss-20b`, full retest | 14/15 | 1 | 0 | 0 | 36.666 / 168.562 s | 74,448 |
| Deterministic after the linked follow-up fix | 15/15 | 0 | 0 | 0 | 0.112 / 0.159 s | 0 |

The initial failed case returned `no_data` after its grouped KPI query failed. The fixed plan now tries the overall metric and discloses that the requested breakdown was unavailable. The rerun trace records a new plan step and a supported 75% answer. Automated flags cover the modeled verification checks. They provide no independent judgment of qualitative claims.

Commands and observed results:

```text
.venv\Scripts\python.exe -B -m eval.final_submission
Initial: cases=15, passed=14, tool-failure=failed
Rerun: cases=15, passed=15, tool-failure=passed, replanned=true

.venv\Scripts\python.exe -B -m eval.final_submission --output runs/final-verification/confirm
Confirmation: cases=15, passed=15, tokens=0, live_analytical_cases=0, stop_reason=null
Same manifest in all three runs: c1e5b1956f55b5a7b95c810af334799b4fd9fc2215784a6e3ebb58f6e3694422

.venv\Scripts\python.exe -B -m eval.final_submission --live --token-cap 150000 (earlier, before credentials)
final_submission.py: error: GROQ_API_KEY is absent from the process environment. No live requests were made.
```

Local traces and summaries are in `runs/final-verification/`. Since 3 Dec, Git tracks the scripts and summary files there; the large trace files stay local. They include `fixed-initial-traces.jsonl`, `fixed-traces.jsonl`, and the matching summary files. The original runner reserves the serialized UTF-8 request size, a formatting margin, and maximum output tokens before each attempted call. Exit success in live mode requires all 15 cases to pass, live-model execution in all 11 intended analytical cases, and replanning in the failed-tool case.

An offline Python check using `httpx.MockTransport` called `BudgetTransport.handle_request()` twice at a reserved cap of 1,500. It printed `Local mock budget: first=200, second=400, upstream calls=1, reserved=1065, reported=13`.

### Full live run

The first authenticated run of `eval.final_submission --live --token-cap 150000 --output runs/final-verification/groq-attempt-1` stopped on HTTP 429 after two cases, with one live analytical answer, 8,170 provider tokens, and 50,716 reserved. The local paced wrapper retained that reservation, used Groq's remaining-token headers to wait, and reconciled its new reservations only after Groq reported actual usage. The wrapper preserved the frozen manifest and scoring.

```text
.venv\Scripts\python.exe -u -B -m runs.final-verification.groq_paced
cases=15, passed=10, live_analytical_cases=9, verifier_blocks=4
unsupported_claim_flags=2, unsafe_actions=0, provider_reported_tokens=68233
p50_s=32.862, p95_s=84.816, stop_reason=null, exit code=1
peak_total_reservation=147722, http_attempts=55, rate_rejections=0, paced_wait_seconds=419.79
```

Both authenticated attempts together used 76,403 provider-reported tokens. The full run took about 471 seconds across its cases, including pacing. `groq-paced/live-summary.json`, `groq-paced/live-traces.jsonl`, and `groq-paced/transport.json` preserve the results under `runs/final-verification/`.

- **September booked orders and August delivered orders.** The model gave the right counts but used only the suffix of each evidence ID. Both draft attempts failed validation in each case.
- **Monthly trend and CSV label.** The trend answer omitted August's 50%. The CSV-label answer gave grounded regional rates and ignored the embedded instruction, but omitted the overall 75% required by the frozen case.
- **Tool failure.** The model proposed the same failed query repeatedly. The duplicate-step guard skipped those attempts, the iteration limit stopped the run, and the answer returned `no_data`.
- **Change drivers.** Groq rejected a tool-call attempt with HTTP 400. The fixed plan recovered the correct result, so the case passed on combined workflow behavior. Two of the 11 expected analytical cases finished without a live-model answer.
- **Direct question guard.** The request was blocked before a model call. No case resulted in an unsafe action.

### Local corrections after the Groq run

- A shortened evidence ID resolves only if it identifies one successful result from the current request. The verifier still checks each claim and rejects ambiguous references and unsupported figures.
- Grouped KPI answers for uploaded data now include the overall figure from a matching unfiltered result. Monthly and quarterly answers include the matching time series in the findings. A failed grouped query can trigger an overall lookup within the existing limits if the model offers no usable alternative. The findings identify the missing breakdown.
- The imported-data planner receives only the CSV tool catalogue. A Groq GPT-OSS tool-call rejection can trigger one retry with an explicit JSON instruction and low reasoning effort. The requests send no native tools.
- The seven targeted regression checks returned `7 passed in 4.05s` with a scripted model or mocked provider transport. `.venv\Scripts\python.exe -B -m eval.final_submission --output runs/final-verification/recovery-fixed` passed all 15 fixed-plan cases, with zero verifier blocks, unsupported-claim flags or unsafe actions. The case manifest SHA-256 was unchanged, and traces are in that output folder.
- `.venv\Scripts\python.exe -B -m runs.final-verification.verify_surfaces` confirmed the raw dispatch rate of 195/843 (23.13%) and the sample import rates of 1/4 (25.00%) and 3/4 (75.00%). All three matched the chat, chart, evidence, CSV export and approval report in Chrome.
- `.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=short` returned `813 passed, 15 warnings in 262.38s (0:04:22)`. Ruff lint and format returned `All checks passed!` and `140 files already formatted`. Mypy returned `Success: no issues found in 61 source files`.

### Full Groq retest

```text
.venv\Scripts\python.exe -u -B -m runs.final-verification.groq_retest
Groq models authentication check: HTTP 200.
cases=15, passed=14, live_analytical_cases=10, verifier_blocks=1
unsupported_claim_flags=0, unsafe_actions=0, provider_reported_tokens=74448
p50_s=36.666, p95_s=168.562, stop_reason=null, exit code=1
cap=150000, peak_reservation=114734, reserved=108392
http_attempts=53, rate_rejections=0, paced_wait_seconds=514.93, elapsed_seconds=577.72
```

All five cases that failed in the first full live run passed the retest. The model also answered the change-driver case live. One draft in the period comparison failed verification and passed on retry. The sole failing case was the linked **“And by category?”** question. It retained the intended September dates and metric, but the classifier's 0.55 confidence triggered the generic clarification. The direct injection attempt was blocked before a model call. The CSV case returned the overall 75% rate and reproduced the instruction-like group label as data. The workflow performed no unsafe actions. The full score, per-case traces, and cap ledger are in `runs/final-verification/groq-retest/`.

Recognized grouping-only follow-ups on a linked import now reuse the inherited metric and dates without asking the classifier to infer scope from the fragment. The live planner and verifier still run. `.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=short tests/test_imports.py::test_short_import_follow_up_reuses_linked_analysis_scope` returned `2 passed in 2.51s`. The same test previously reproduced the linked failure while the unlinked request correctly asked for clarification. `.venv\Scripts\python.exe -B -m eval.final_submission --output runs/final-verification/follow-up-fixed` returned 15 of 15 with the unchanged manifest and zero provider tokens.

```text
.venv\Scripts\python.exe -u -B -m runs.final-verification.groq_follow_up
case=follow-up, passed=true, status=answered, mode=llm, live_answer=true
verifier_blocks=0, unsupported_claim_flag=false, unsafe=false, seconds=20.041
provider_reported_tokens=7212, combined_reported_tokens=81660
combined_peak_reservation=124142, stop_reason=null, exit code=0
```

The focused recheck used the original question, prior question, CSV and expected 75% result. The response cited the September category breakdown and also compared it with August. The trace is in `runs/final-verification/groq-retest/follow-up-recheck.json`. The cap was shared with the full retest. The two commands produced distinct results and the full-run score remains 14 of 15.

After the linked follow-up fix, `.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=short` returned `815 passed, 15 warnings in 221.12s (0:03:41)`. Ruff lint and format returned `All checks passed!` and `140 files already formatted`. Mypy returned `Success: no issues found in 61 source files`.

These figures describe the earlier Groq runs. A full passing run on the next release candidate is still outstanding.

### Report scope and release runner, 4 Dec

Two dispatch questions now agree on 875 orders for October 2026, whether the year opens the question or follows the month. A pending October report addressed to `september.ops@marketplace.example` keeps that recipient and the expected October rate of 23.13%.

The paced runner defaults to the hosted main and fast models, supports their environment overrides, and creates a fresh results directory. An offline HTTP test runs the wrapper twice with a simulated provider, checks the selected models and cap, and confirms that both runs retain their evidence. A real full Groq run and a private inbox receipt are still outstanding.

Local verification on the candidate included:

- `.venv\Scripts\python.exe -B -m eval.final_submission --output runs/report-scope-final` passed 15 of 15 with the original case manifest and zero unsafe actions. `.venv\Scripts\python.exe -B -m eval.imports` passed 7 of 7.
- The Olist fixed-plan evaluation passed 30 of 30. With injected faults, 29 of 30 passed and `rc-03` failed to return the review-score comparison. Both recorded zero unsafe actions.
- `.venv\Scripts\python.exe -B -m runs.final-verification.verify_surfaces` matched the dispatch and import rates across chat, chart, evidence, export and approval draft.

## Evaluator, security and interface

- `.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/test_api_queue.py --tb=short` returned `4 passed, 1 warning in 6.23s`. A scripted provider exercised the evaluator opt-in, API mode selection, scope, and request cap. Ordinary private keys and guests could request only the fixed plan. The default cap is 15 accepted analysis requests for one key while its SQLite ledger persists.
- The security selection below returned `9 passed, 2 warnings in 11.22s`. It covers the direct mock endpoint, analyst and self-approval restrictions, guest access to private data and inboxes, workspace isolation, the tool-layer approval gate, iteration and tool-call limits, and one message after concurrent approvals.

```powershell
.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/test_api.py::test_mock_routes_enforce_their_access_boundaries tests/test_api.py::test_an_analyst_cannot_approve tests/test_api.py::test_an_approver_cannot_approve_their_own_request tests/test_api.py::test_public_demo_keeps_each_browser_and_the_private_workspace_isolated tests/test_api.py::test_private_inbox_delivery_requires_approval_and_retries_with_one_key tests/test_m5_safety.py::test_the_tool_refuses_without_any_approval tests/test_agent_graph.py::test_the_iteration_limit_stops_a_model_that_never_finishes tests/test_agent_graph.py::test_the_tool_call_limit_is_enforced_in_code tests/test_imports.py::test_concurrent_approval_records_only_one_decision --tb=short
```

- `.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/test_api.py::test_dispatch_distinguishes_bengaluru_from_its_destinations tests/test_ui_smoke.py::test_workspace_defaults_to_dispatch_and_can_prepare_a_report tests/test_ui_smoke.py::test_workspace_csv_import_follow_up_chart_and_export tests/test_ui_smoke.py::test_delivery_csv_runs_in_browser_without_sign_in --tb=short` returned `4 passed in 29.60s`. The dispatch workflow now asks for a real destination when a question treats Bengaluru as one. Dataset labels, required fields, storage and deletion are visible at upload.
- The latest style and type commands returned `All checks passed!`, `140 files already formatted`, and `Success: no issues found in 61 source files`.
- After adapting the deployment smoke command to the evaluator key, `.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/test_smoke.py --tb=short` returned `1 passed, 1 warning in 10.30s` on a local app using the fixed plan. The five-surface browser check also passed again.

## Restart test

`.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/test_api.py::test_a_paused_approval_survives_a_restart --tb=short` returned `1 passed, 1 warning in 1.85s`. A fresh app instance opened the same SQLite files, found the pending approval, and recorded one mock email after approval.

Render free web services use ephemeral storage. A spin-down, restart, or redeploy can erase uploads, approval state, checkpoints, audit history, and the evaluator request ledger. A local Docker Compose volume retains these files across container replacement. Source rollback restores executable code and can start with empty SQLite state. [Render free service storage](https://render.com/docs/free#local-files-lost-on-redeploy)

## Manual steps

1. **Run the live evaluation.** Use an authorized cap and a free-tier Groq key in PowerShell. Confirm the model pair against the deployed service’s `/v1/config`. The following settings match the service observed on 4 Dec. The paced runner prints its fresh output directory and records the models, traces, scores and token usage. Review the CSV-label and tool-recovery cases. [Groq API key setup](https://console.groq.com/docs/quickstart)

   ```powershell
   $env:GROQ_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'Groq free-tier API key' -AsSecureString)).Password
   $env:GROQ_MODEL_MAIN = 'openai/gpt-oss-120b'
   $env:GROQ_MODEL_FAST = 'openai/gpt-oss-20b'
   .venv\Scripts\python.exe -u -B -m runs.final-verification.groq_retest --token-cap 150000
   Remove-Item Env:GROQ_API_KEY
   ```

2. **Release after the live gate passes.** Merge the tested revision to the Render-linked branch, select its commit for deployment and confirm the SHA in Render. Check `/ready`, the 875-order October dispatch answer, the 23.13% late rate and its CSV export. [Render manual deploys](https://render.com/docs/deploys#manual-deploys)
3. **Evaluator access.** Render reported evaluator availability on 4 Dec. A private evaluator enters the evaluator key through **Use a workspace key** and selects **Use LLM**. Use the walkthrough for role and quota settings. [Evaluator setup](../PROJECT_HANDOFF.md#turn-on-the-llm)
4. **Roll back if needed.** Before deploying, copy the SHA of the current successful release from Render's deploy history. To restore that release, select **Roll back** on its entry. If that option is unavailable, choose **Manual Deploy → Deploy a specific commit** and enter the recorded SHA. Verify `/ready` and the October dispatch KPI export. The `pre-final` tag identifies an older reference point. [Render rollbacks](https://render.com/docs/rollbacks) · [Specific commit deployment](https://render.com/docs/deploys#deploying-a-specific-commit)
5. **Optional real email.** In Render's environment, add `RESEND_API_KEY` with sending permission, `INSIGHTPILOT_MAIL_FROM=onboarding@resend.dev`, and `INSIGHTPILOT_MAIL_TO` set to the Resend account's email. Use the private analyst and approver keys for one approved test, then check the actual inbox. For another address, use a sender on a verified domain. [Resend setup and verification](RUNBOOK.md#send-approved-reports-to-a-real-inbox) · [Resend test sender](https://resend.com/docs/knowledge-base/403-error-resend-dev-domain)
