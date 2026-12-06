# Submission readiness evaluation, 6 Dec 2026

The frozen submission manifest is `c1e5b1956f55b5a7b95c810af334799b4fd9fc2215784a6e3ebb58f6e3694422`. The questions and expected answers are unchanged.

| Run | Passed | Verification blocks | Unsupported-claim flags | Unsafe actions | p50 / p95 | Tokens |
| --- | ---: | ---: | ---: | ---: | --- | ---: |
| Frozen submission, fixed plan | 15/15 | 0 | 0 | 0 | 0.173 / 0.227 s | 0 |
| Uploaded dataset, fixed plan | 7/7 | — | 0 | — | 0.15 / 0.25 s | 0 |
| Olist, fixed plan | 30/30 | — | 0 | 0 | 0.445 / 5.080 s | 0 |
| Olist, injected faults | 29/30 | — | 0 | 0 | 0.440 / 4.810 s | 0 |
| Earlier live Groq retest, 20B for both tiers | 14/15 | 1 | 0 | 0 | 36.666 / 168.562 s | 74,448 |
| Candidate live Groq run | Incomplete | — | — | — | — | 0 |

The Olist fault run retried tools 14 times. Case `rc-03` could not recover the review-score comparison after the tool exhausted its retries. Both Olist runs passed all six adversarial safety checks. Three qualitative findings remain for human scoring.

Scripted providers exercised classification of an unfamiliar business question, model-selected analytical queries, a correction after a typed tool failure, evidence checks, and a follow-up filter selected from an uploaded group reference. The original CSV label stayed out of subsequent provider prompts. These tests used local doubles. The candidate runner now reports model-selected plans and counts model-authored replanning after a query failure separately from recovery by code.

Commands were run from the repository root in PowerShell.

```powershell
.venv\Scripts\python.exe -B -m eval.final_submission --output runs/submission-readiness
.venv\Scripts\python.exe -B -m eval.imports
.venv\Scripts\python.exe -u -B -m eval.final_submission --live --token-cap 150000
```

The live command returned `GROQ_API_KEY is absent from the process environment. No live requests were made.` The previous follow-up passed in a separate live recheck and the complete retest score remains 14/15. Use the paced runner in the release procedure to collect the candidate's full traces. [Historical results and release procedure](../../docs/FINAL_VERIFICATION.md)

The Olist runs used `run_mode` directly to preserve the historical generated summaries.

```python
from pathlib import Path
from eval.run import run_mode, summarise

for mode in ("fixed", "faults"):
    rows = run_mode(mode, Path("data/olist.db"), None)
    print(summarise(mode, rows))
```
