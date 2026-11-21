---
title: Sellers, states and counting rules
type: definition
aliases: seller, sellers, seller ID, customer state, states, state codes, by state, by seller, seller comparison, persistently late sellers, minimum orders
---
- Customer state is where the order was delivered, as a two-letter code such as SP (São Paulo) or RJ (Rio de Janeiro).
- A seller is identified by a 32-character seller ID.
- Seller results count each order once per seller. An order with items from two sellers counts for both, so seller totals can differ slightly from order totals.
- Compare sellers only when each has at least 30 delivered orders in the period. A rate over a handful of orders is noise.
- A seller is persistently late when its late-delivery rate is above the overall rate with at least 30 delivered orders. Even then, the seller's mix of destination states can explain part of the gap.
