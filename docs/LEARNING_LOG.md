# Learning log

What I tried, what failed, why, and what I changed. Incedo said failing is fine if the learning is shown, so
failures are recorded here plainly, with the measured numbers. Newest entries go at the bottom.

## Entry template

```
## <date>: <short title>
**Tried:** what I did and what I expected.
**Happened:** what actually happened, with measured numbers and the command or query that measured them.
**Why:** the cause, labelled MEASURED or INFERENCE.
**Changed:** what I did about it (commit, file or decision ID).
**Next time:** what I would do differently from the start.
```

## 5 Nov 2026: the planted root-cause story did not match the data
**Tried:** I built NovaRetail, a synthetic retailer, and planted four "drivers" of a North revenue drop in
Q3 2026: a stockout, a campaign ending, a lost B2B customer and a returns spike. They were meant to be the answer
key for evaluating the agent. All 35 tests passed.

**Happened (MEASURED in the 5 Nov audit, `docs/AUDIT.md`):**
- North net revenue fell -10.32% from Q2 to Q3 2026, smaller than North's own -19.22% fall a year earlier and in line with the other regions. So it looked like ordinary seasonality, not an anomaly.
- The stockout moved net revenue by -₹0.32M (1.6% of the drop).
- The returns spike moved it by -₹0.36M (1.8%).
- The campaign ending moved it by **+₹27.84M**, in the opposite direction, because the generator had no volume uplift for the discount to lose.
- Only the lost customer was material: -₹8.18M (40%).

**Why:** the tests checked that each driver *existed* in the data (stock was zero, orders stopped), never that it was *big enough* or *pointed the right way*. I wrote the story first and the data second, and nothing compared the two.

**Changed:**
- M2 rewrote the generator so that the drivers were material.
- Driver-size tests were added.
- `data/estimate_drivers.py` measured each driver with independent raw SQL.

**Next time:**
- An answer key has to be measured from the data, never written before it. In the end that lesson went further. A planted answer key, however carefully measured, still tests the agent against a story I invented.
- Incedo (21 Nov meeting) asked for a real dataset and a genuine problem, which led to the Olist migration.
- The new evaluation uses SQL-computed truth and human-verified findings (docs/MIGRATION_PLAN.md, section 6).

## 21 Nov 2026: profiling the real data before choosing the problem
**Tried:** I loaded the Olist CSVs with every row kept, profiled them, and tested four hypotheses before writing any agent code, rather than choosing the problem first.

**Happened (MEASURED, docs/DATA_PROFILE.md and docs/HYPOTHESES.md):**
- Two of the four hypotheses did not hold up:
  - "A few sellers cause most late deliveries" (H3) is weak: 54 sellers with over twice the average late rate account for 11.4% of late deliveries.
  - Freight share is unrelated to lateness (r = 0.007).
- A pattern I had not looked for did show up: RJ's extra lateness is in transit, not at seller hand-over.
- The data needed 15 explicit decisions (D1 to D15). Examples:
  - lateness compared by calendar date;
  - one review per order;
  - 1,382 orders with out-of-order timestamps flagged, not dropped.

**Why:** real data is messier than generated data, and my plausible-sounding hypotheses were only half right.

**Changed:** the problem statement (FINDINGS.md) uses only the supported results, and lists the unsupported ones as things the agent must not claim.

**Next time:** profile and test hypotheses first, every time, before designing features.

## 21 Nov 2026: a date index made whole-window queries slower, not faster
**Tried:** indexes on purchase date for every table the tools read, expecting faster period queries.

**Happened (MEASURED):**
- Whole-window queries took 1,631 to 1,816 ms.
- With the index bypassed, the same queries took 46 to 304 ms.

**Why (INFERENCE from the timings):** for a range that matches nearly every row, SQLite still walked the index and fetched each row separately, which is slower than reading the 100k-row table straight through.

**Changed:** only ID lookups are indexed, and seller questions read a table that already carries each order's outcome (D16). The planned tool queries now take 34 to 270 ms.

**Next time:** time the real queries before adding an index. An index helps a selective filter, not an aggregate over most of a table.

## 21 Nov 2026: small numbers failed the verifier
**Tried:** templates printing every figure with 2 decimals.

**Happened (MEASURED):**
- A root-cause answer was held for review with groundedness 0.85.
- "-0.31" for a mix effect of -0.312, and "0.10" for 0.0995, were rejected.

**Why:** the verifier allows 0.5% relative error. 0.31 against 0.312 is 0.6% off, so two decimals are not precise enough for numbers below 1.

**Changed:** templates print as many decimals as the 0.5% rule needs (`fixed()` in `agent/fallback.py`): 4.50 but 0.312 and 0.0995.

**Next time:** derive output precision from the checker's tolerance, not from habit.

## 21 Nov 2026: the first real-data evaluation run found a bug in reading questions
**Tried:** the 30 frozen cases in fixed-plan mode, the first run after freezing.

**Happened (MEASURED):** 29 of 30. kpi-07, "What was the freight share in the first half of 2018?", was classified as a request to share a report by email, so it asked for a recipient instead of answering.

**Why:** the share pattern matched the noun "share".

**Changed:**
- The pattern no longer matches "freight share", "market share" or "share of", and a regression test was added.
- The expected answer was not touched. The rerun scored 30 of 30.
- The first run's results are kept in `eval/archive/real_fixed_first_run_2026-11-21.json`.

**Next time:** questions in the evaluation should use the business's own words. This bug was invisible with NovaRetail's revenue questions.

## 21 Nov 2026: on Windows, Python wrote the prompts with CRLF
**Tried:** rewriting the prompt files with `Path.write_text`.

**Happened (MEASURED):** a test that reads the prompts back after a simulated CRLF checkout failed, because the files themselves had CRLF line endings.

**Why:** on Windows, `write_text` turns `\n` into `\r\n`, while the repo keeps prompts in LF (`.gitattributes`) so their bytes match the LLM cache keys.

**Changed:** the files were rewritten with LF. The prompt version did not change, because prompts are read with universal newlines.

**Next time:** write files whose bytes matter with `write_bytes` or `newline="\n"`.

## 21 Nov 2026: the first real-LLM runs on the new data
**Tried:** the four root-cause cases with `gpt-oss-120b`, then a 12-case subset after fixes. The subset was sized to fit the free tier's 200,000 tokens a day.

**Happened (MEASURED, `eval/results/agent_subset.json`):**
- **First run: 0 of 4.**
  - rc-01 was held for review: the model wrote "-0.31" for -0.312 and "0.10" for 0.0995, both correctly rounded but more than 0.5% off.
  - rc-03 and rc-04 were labelled root cause with no period, so the agent asked for a period.
  - rc-02 quoted the delivery-stage tool's single-seller rates (RJ 12.26%, MG 4.63%) as the states' rates, which are 12.14% and 4.59%.
- **After the fixes: 9 of 12 on the subset.** Every released answer was verified, with 0 unsafe actions, p50 / p95 of 30.9 / 70.2 s, and 100,286 tokens.
  - kpi-10 left out the overall rate.
  - rc-04 didn't name the top seller.
  - glo-01 read "What is the late-delivery rate?" as asking for the figure.
- **The finding checks** (reported, not scored) would pass 1 of 3:
  - rc-02 described "the rise in RJ's rate", which nobody asked about, despite a prompt rule against it.
  - rc-04 claimed "the hand-over stage is the main contributor", a sentence with no number for the verifier to check.

**Why:**
- The verifier only accepted correct rounding for amounts written with a scale word.
- The model's intent can be valid as language and still impossible to run.
- Number grounding proves a figure exists in the evidence. It cannot judge framing, or a claim with no number in it.

**Changed:**
- Correct rounding is accepted for any figure written with decimals and two or more significant digits. The mutation tests still catch every altered number.
- When the model's intent cannot run and the rules read the question as a lookup, the rules decide.
- Code adds the state-gap steps to LLM plans.
- The draft prompt says the stage tool covers single-seller orders only.
- No expected answer was changed. kpi-10 (which asks for the overall rate as well as the top state) and glo-01 (an ambiguous question) may be over-strict as cases. Per the rule, that is for Karan to decide: retire and replace them with a log entry, not edit them.

**Next time:** check claims as well as numbers. An LLM judge that compares each sentence with its cited result is the missing layer, and real data exposed it within one run.

## 23 Nov 2026: the first Render build of the real-data image failed
**Tried:** declaring `KAGGLE_USERNAME` and `KAGGLE_KEY` in `render.yaml` with `sync: false`, and reading them in the Docker build stage as build arguments.

**Happened (MEASURED, Render build log, 23 Nov 09:59 UTC):** the build stopped at the download step with "No Kaggle token", exit code 2. Nothing was deployed, and the previous version stayed live.

**Why (from Render's documentation, read the same day):**
- Render "ignores any environment variables with `sync: false`" added after a Blueprint was created, so the two variables never existed on the service.
- Render also passes environment variables to `docker build` as build arguments, and warns: "do not reference any build arguments that contain sensitive values … use a secret file instead."

**Changed:**
- The token is now a Render Secret File named `kaggle.json`, read through `RUN --mount=type=secret,id=kaggle_json`, so it never reaches an image layer or build-argument metadata.
- The token build arguments are gone.
- `kaggle.json` is in `.dockerignore`, because Render copies secret files into the build context.
- The fetcher accepts the classic `{"username","key"}` file or a single API token. Neither has been tried against Kaggle yet.

**Next time:** read the hosting platform's rules for secrets before writing a build that needs one. A CI build from a fixture proved the Dockerfile works, but not that the real secret reaches it.
