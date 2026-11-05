---
title: Region mapping
type: reference
aliases: regions, North, South, East, West, unassigned, sales territory
---
NovaRetail has four regions: North, South, East and West.

A sale belongs to the region on the order (orders.region_id), not the customer's home region. Customers often buy outside their home region, so "orders in North" and "customers based in North" are different questions.

Orders with no region cannot be attributed to any region. Report them separately as "unassigned". Never drop them silently or share them out across regions.
