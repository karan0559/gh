---
title: Analysis playbook for revenue changes
type: playbook
aliases: revenue drop, revenue fall, why did revenue change, root cause, seasonality, seasonal dip, anomaly, how to investigate
---
Follow these steps before attributing a revenue change to any cause.

1. Check seasonality. Compare with the same quarter last year, and compare last year's change between the same two quarters. A dip that repeats every year is seasonal, not an anomaly.
2. Compare with peer regions. A change every region shares is unlikely to have a local cause.
3. Split the change into gross revenue, discounts and refunds.
4. Break the change down by product, channel and customer, then look for evidence of a cause for each large movement: stock levels, campaign dates, a customer's ordering history, and return reasons. Check every large fall, not only the first few. Look for campaigns that ran in the earlier period and ended before the later one, compare return reasons between the two periods, and check each falling customer's last order date. Count and group in the query rather than listing raw rows.
5. Do not treat the largest movement as the cause. A large change can be ordinary variation. Name a cause only if separate evidence supports it. Zero stock counts as a stockout only if sales also stopped in those weeks, because stock records can read zero while sales continue.
6. Say how much of the change remains unexplained. If the data does not support a conclusion, say so.
