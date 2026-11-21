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
