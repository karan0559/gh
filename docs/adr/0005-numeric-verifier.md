# ADR 0005: Verify numbers in code instead of with an LLM judge

**Status:** accepted, 5 Nov 2026

## Context

The brief requires hallucination checks. The original plan had an LLM judge label each claim as supported or unsupported. The free tier allows 200,000 tokens a day, and a root-cause run already uses about 16,000.

## Decision

`agent/verify.py` checks each draft in code. Every number must match a tool result within 0.5% **and** to the precision it is written in. Dates must appear in the evidence. Citations must exist. Personal data fails the draft. A failed draft is regenerated once, then flagged `needs_human_review`.

## Alternatives rejected

- **An LLM judge.** It costs tokens on every answer, varies between runs, and shares the weaknesses of the model it is judging.
- **Trusting citations alone.** A citation can point at evidence that does not contain the number.

## Consequences

- The check is deterministic and runs in CI with no network.
- Mutation testing changed the rule. The 0.5% tolerance alone let 7 of 82 wrong numbers through: 0.5% of ₹245.14M is ₹1.2M, so ₹246.14M passed. Precision as written was added for that reason (`docs/PLAN.md`, M5).
- **It proves a number exists, not that the sentence is right.** It ignores sign, and "West fell 11.46%" passes if 11.46% is South's figure. It cannot judge a claim of cause. These are in the README's Known limits. An LLM judge would address some of this at a token cost, and it is the first thing to reconsider on a paid tier.
