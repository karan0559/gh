# Findings: what the Olist data supports

Phase 2 of the real-data migration. Every number here is copied from [HYPOTHESES.md](HYPOTHESES.md), which
`python scripts/hypotheses_report.py` regenerates from the database, with each query shown. Base population:
96,203 delivered orders purchased from 2017-01 to 2018-08. Definitions are in
[DATA_DECISIONS.md](DATA_DECISIONS.md).

**All of these are correlations in observational data.** None proves a cause, and each comes with the
confounders that could explain it.

## Verdicts

| ID | Hypothesis | Verdict | Effect size and rows |
|---|---|---|---|
| H1 | Late deliveries go with lower review scores | **Supported, strongly** | Mean score 2.271 late against 4.291 on time; difference -2.02 (95% CI -2.059 to -1.981). 1-2 star share 62.40% against 9.25% (6.75 times). Based on 6,378 late and 89,182 on-time reviewed orders. |
| H2 | Late-delivery rates differ a lot by customer state and by seller | **Supported** | States (17 with at least 500 orders): 4.06% (PR, 4,903 orders) to 17.53% (MA, 713 orders), 4.32 times. Sellers (625 with at least 30 orders): 10th percentile 1.47%, median 5.49%, 90th percentile 12.67%. 35 sellers are above the overall rate by more than z = 3, where chance alone would give about 0.8. |
| H3 | A small set of sellers accounts for a large share of late deliveries or low reviews | **Weak** | 54 sellers with a late rate over twice the overall rate handle 4.5% of orders but 11.4% of late deliveries: over-represented, but only about a ninth of the problem. Ranked by late count, the top 10% of sellers hold 73.7% of late orders but also 62.7% of all orders, so most of that is volume. For 1-2 star reviews, 28 sellers hold 6.0% of low reviews and 2.3% of orders. |
| H4 | Freight share or distance relates to delays or low reviews | **Distance: weak to moderate. Freight share: not supported** | Late rate rises across distance quintiles from 4.6% (up to 116 km) to 9.79% (877 km and over); r = 0.076 over 94,460 orders. Average score 4.29 down to 4.063. Freight-share quintiles: late rate flat at 6.45% to 7.06%, r = 0.007 over 96,203 orders. Within distance bands there is no consistent rise with freight share. |

### H1 details and caveats
- **There is a dose-response.** The share of 1-2 star reviews is 12.42% for orders arriving on the promised day, 32.14% at 1-3 days late, 67.62% at 4-7 days late and 80.15% at 8-14 days late.
- **The gap holds within the largest states and within single-item orders:**
  - SP: 2.55 late against 4.325 on time.
  - RJ: 1.914 against 4.244.
  - MG: 2.36 against 4.28.
  - Single-item orders: 2.28 against 4.356.
- **Review timing matters (D11).**
  - For 4,748 of the 6,378 reviewed late orders, the latest review was written before the order arrived.
  - Using only reviews written after arrival, late orders score 3.526 against 4.292, and the 1-2 star share is 25.09% against 9.23%. The gap is smaller but still clear.
  - Much of the very low scoring is customers complaining while they wait.
- **Confounders not ruled out:** product quality, the seller, and price could drive both lateness and low scores. The stratified checks reduce this risk but don't remove it.

### H2 details and caveats
- **State rates partly follow distance from the sellers.** Sellers are concentrated in SP: 1,849 of 3,095.
- **Rio de Janeiro is the clear exception (C3).**
  - Across all delivered orders, RJ's late rate is 12.14%, against 4.59% for MG.
  - For the single-seller comparison below, the late rates are 12.26% and 4.63%. Average distances are 489 km and 533 km.
  - RJ sellers hand over late about as often as MG sellers: 9.22% against 9.0%.
  - The carrier leg takes longer: 12.1 days against 8.8.
  - The promised time is similar: 26.9 days against 25.1.
  - Longer transit is the clearest measured difference in this comparison. The cause remains open.
- **Seller rates are confounded by where each seller ships to.** A seller selling mostly to RJ or the north-east will look worse. The seller comparison does not adjust for this yet.

### H3 details and caveats
- **Where late single-seller orders lose time:**
  - The seller handed over before the shipping limit in 72.23% of them (4,708 of 6,518 late orders). That points to the carrier leg.
  - Late hand-over still matters: it appears in 27.75% of late orders, against 7.6% of on-time orders.
- **A multi-seller order counts for each of its sellers (D14).** This affects about 1.3% of orders with items.

### H4 details and caveats
- **The delivery estimate already grows with distance:** 16 promised days for the nearest quintile, 31.1 for the farthest. That absorbs part of the effect.
- **Distance is tangled with state.** RJ, again, doesn't fit.
- **Delivery time relates to review score more strongly than distance does:** r = -0.334 against -0.061.

### Found along the way (C1 and C2; not tested for cause)
- **The late rate is not stable over time:**
  - By quarter: 3.37% in 2017-Q3, 8.69% in 2017-Q4, 12.88% in 2018-Q1, 4.17% in 2018-Q2.
  - By month: 12.4% in 2017-11, 14.13% in 2018-02 and 18.96% in 2018-03.
- **Average review score dips in the same months:** 3.881 in 2018-02 and 3.812 in 2018-03.
- **Recorded late hand-over occurred in 19.49% of 2,652 late single-seller deliveries** purchased in Q1 2018. This is a share of orders, while transit durations measure elapsed days.
- **What drove the spikes has not been investigated.** It is a candidate for the agent to analyse, and nothing about it may become an expected answer until a person has checked it with SQL.

## Proposed business problem

Based only on H1, H2, the distance part of H4, and the transit finding (C3):

> "I run delivery operations for the marketplace. Late deliveries are where our one- and two-star reviews come
> from. Every month I need to know where lateness is concentrated: which customer states and which sellers,
> whether the time was lost in the seller's hand-over or in transit, and how it is trending. I want sellers who
> are persistently late flagged for follow-up, and the monthly summary sent to my leads, but nothing goes out
> and no seller is flagged until I approve it."

It is a genuine problem in this data. Late orders get 1-2 star reviews 6.75 times as often, and late rates differ more than fourfold between states. The agent's existing strengths fit it directly: governed metrics, change analysis, verified numbers, approval before any write.

What the data does **not** support, so the agent must not claim it:
- that a small group of sellers causes most late deliveries (H3 is weak);
- that freight cost drives lateness (H4, freight share);
- any cause for the Q4 2017 and Q1 2018 spikes until one is tested.

## Five example questions

1. "What was our late-delivery rate in Q1 2018, and how does it compare with Q4 2017?"
2. "Which customer states had the highest late-delivery rate in the first half of 2018?"
3. "Why are deliveries to RJ late so much more often than deliveries to MG?"
4. "Which sellers with at least 30 orders are persistently late, and is it their hand-over or the transit?"
5. "How much lower are review scores when an order arrives late?"

These two need approval:
- "Email the March 2018 late-delivery summary to ops-leads@marketplace.example"
- "Flag the five most-late sellers for a review"
