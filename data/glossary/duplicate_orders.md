---
title: Duplicate order handling
type: reference
aliases: duplicates, de-duplication, deduplicate, order_ref, repeated orders, double counted
---
The source system sometimes records one order more than once. Duplicates share an order_ref but have different order_id values.

Rule: keep the row with the lowest order_id for each order_ref, among completed orders. Remove duplicates before filtering by region or date.

All governed metrics already apply this rule. Hand-written SQL must apply it too, or totals will be overstated.
