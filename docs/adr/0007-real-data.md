# ADR 0007: Move from synthetic data with planted answers to the real Olist dataset

**Status:** accepted, 21 Nov 2026 (approved by Karan; plan in [MIGRATION_PLAN.md](../MIGRATION_PLAN.md))

## Context

Until 21 Nov the agent ran on NovaRetail, a synthetic retailer with four planted "drivers" of a revenue drop. The evaluation then checked whether the agent found what had been planted.

That design had two problems:
- **The planted story didn't match its own data at first.** The 5 Nov audit found two drivers too small to matter and one pointing the wrong way ([LEARNING_LOG.md](../LEARNING_LOG.md)).
- **It tests the agent against an answer I invented,** however carefully it is measured afterwards.

In a meeting, Incedo asked for three things:
- a real dataset;
- a genuine business problem;
- visible learning about how production systems work.

## Decision

- **Use the Olist Brazilian E-Commerce Public Dataset.** It has about 99k real, anonymised marketplace orders from Kaggle, under CC BY-NC-SA 4.0.
- **Choose the problem from the data, not before it.** Four hypotheses were tested with SQL first ([HYPOTHESES.md](../HYPOTHESES.md)). Only the supported ones shaped the problem: late deliveries and low reviews, by state, seller and delivery stage ([FINDINGS.md](../FINDINGS.md)).
- **Keep the agent's architecture.** The governed tools, SQL guard, numeric verifier, approval gate, failure handling, evaluation harness, Docker and CI stay. Change the metric layer, the domain tools, the glossary, the prompts and the evaluation cases.
- **Freeze expected answers before any run.**
  - Numeric expected values come from independent SQL over the raw tables, frozen before any agent run.
  - Finding cases are scored only after a person verifies them.
  - Nothing is planted.
- **Keep the synthetic generator as a test fixture only.** It still serves the generator's own tests and the SQL guard's attacks. A separate small Olist-format fixture drives the tool, agent and API tests, so CI needs no Kaggle token.

## Alternatives rejected

- **UCI Online Retail II** (the backup): transactions only. It has no delivery dates, reviews or sellers, so the rich, checkable problem (lateness against reviews against stage) would not be available.
- **Keep NovaRetail and add real data alongside it:** two domains would double the prompts, glossary and tests, for no benefit to the reader.
- **Plant a story in the real data:** this would repeat the original mistake.

## Consequences

- **The data needs explicit cleaning decisions:** D1 to D16 in [DATA_DECISIONS.md](../DATA_DECISIONS.md). Every order is kept and problems are flagged.
- **Answers are correlations in observational data.** The agent says where and when lateness changed, not why. The glossary, prompts and templates enforce that.
- **The database is 196.5 MB.** The image downloads the data at build time, with the Kaggle token mounted as a build secret (a Render Secret File named `kaggle.json`), because raw data is never committed.
- **The licence forbids commercial use.** That suits a learning project, but the same data could not serve a paying client.
- **LLM results from before 21 Nov no longer apply.** The NovaRetail results and LLM cache are archived in `eval/archive/`.
