# ADR 0003: Prefer governed tools over free-form SQL

**Status:** accepted, 6 Nov 2026. Still in force after the move to real data (ADR 0007): the domain tools are now `compute_metric`, `compare_periods`, `explain_rate_change` and `check_delivery_stage`.

## Context

Net revenue has traps: `orders.revenue` is gross, duplicates must be removed by `order_ref`, and refunds belong to the order date. The core rule of the project is that the LLM never computes numbers.

## Decision

Give the model tested tools for its main work: `compute_metric`, `compare_periods`, `decompose_change` and `check_evidence`. The model chooses what to check and on which IDs; tested code decides how. `run_sql` stays available but is validated, read-only, and blocks PII columns.

## Evidence, and what it does not show

**No controlled ablation was run.** `docs/PLAN.md` section 2 cut ablations from M6 in favour of 32 cases and one baseline. The evidence is an informal before-and-after from M4, recorded in `docs/PLAN.md`:

- With only `run_sql`, `gpt-oss-120b` found 0 of 4 planted drivers across three runs. Its queries were too coarse: summing stock over a quarter hides zero-stock weeks.
- After the four cause checks became `check_evidence`, it found 3 of 4 on the next run.

That is a handful of runs, and prompts changed in the same period, so it suggests the effect but does not isolate it.

## Alternatives rejected

- **Free-form SQL only.** Flexible, but see above. `sql_guard` can make a query safe; it cannot make it correct.
- **Fixed plan only, with no LLM.** Deterministic, and it exists as the fallback, but it cannot interpret open questions.

## Consequences

- Net revenue is defined once, in `tools/metrics.py`, and checked against independent SQL in `eval/reference.py`.
- A new kind of question may need a new tool.
- `run_sql` can still answer the wrong question correctly. This is in the README's Known limits.
