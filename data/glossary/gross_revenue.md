---
title: Gross revenue
type: definition
aliases: gross sales, list value, orders.revenue, revenue column
---
Gross revenue is the value of what was sold before any discounts or refunds. It is the sum of the line values on each order.

Warning: the database column orders.revenue holds GROSS revenue, despite its name. Never report that column as net revenue.

Gross revenue uses the same order rules as net revenue: completed orders only, with duplicates removed.
