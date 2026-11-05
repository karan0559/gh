"""The no-LLM path: a fixed plan and a template answer, used when the LLM is unavailable or turned off.

It follows the analysis playbook and holds no knowledge of the planted story. Which products and customers it
investigates comes only from earlier tool results, and a test checks this file contains no planted ID.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from agent.entities import Entities, NamedPeriod
from agent.registry import ToolCall
from agent.schemas import Draft, Finding, PlannedStep

TOP_PRODUCTS_FOR_STOCK = 8
TOP_PRODUCTS_FOR_RETURNS = 5
TOP_CUSTOMERS = 3
TOP_UNEXPLAINED = 3
MIN_RETURNS_FOR_SPIKE = 10
RETURN_SPIKE_RATIO = 2
DECOMPOSE_TOP_N = 8
MIN_CUSTOMER_SHARE_PCT = 2.0
MAX_ANSWER_CHARS = 900
SEASONAL_YEAR_ON_YEAR_BAND_PCT = 5.0
METRIC_LABELS = {
    "net_revenue": "Net revenue",
    "gross_revenue": "Gross revenue",
    "order_count": "Order count",
    "aov": "Average order value",
    "return_rate": "Return rate",
}
_SAFE_ID = re.compile(r"^[A-Z]+-[A-Z0-9-]+$")
_OTHER_GROUP = "all_other"


def _period_arg(period: NamedPeriod) -> dict[str, str]:
    return {"start": period.start.isoformat(), "end": period.end.isoformat()}


def _filters_arg(entities: Entities) -> dict[str, Any]:
    return entities.filters().model_dump(exclude_none=True)


def _in_list(values: Sequence[str]) -> str:
    """Quote IDs for SQL. They come from tool results, so anything unexpected is dropped."""
    return ", ".join(f"'{value}'" for value in values if _SAFE_ID.match(value))


def _region_clause(entities: Entities, table: str) -> str:
    return f" AND {table}.region_name = '{entities.regions[0]}'" if len(entities.regions) == 1 else ""


def first_steps(intent: str, entities: Entities, question: str) -> list[PlannedStep]:
    """The opening steps for each kind of question."""
    if intent == "definition":
        return [PlannedStep(tool="lookup_glossary", args={"term": question}, why="Find the definition.")]
    if entities.target is None:
        return []
    metric = entities.metric or "net_revenue"
    if intent == "kpi_lookup":
        args = {"metric": metric, "period": _period_arg(entities.target), "filters": _filters_arg(entities)}
        if entities.group_by:
            args["group_by"] = entities.group_by
        return [PlannedStep(tool="compute_metric", args=args, why="Look up the metric.")]
    if entities.baseline is None:
        return []
    if intent == "comparison":
        group_by = entities.group_by or ("region" if len(entities.regions) > 1 else None)
        filters = _filters_arg(entities)
        args = {
            "metric": metric,
            "period_a": _period_arg(entities.baseline),
            "period_b": _period_arg(entities.target),
            "filters": filters,
        }
        if group_by:
            args["group_by"] = group_by
        return [PlannedStep(tool="compare_periods", args=args, why="Compare the two periods.")]
    return _root_cause_opening(entities)


def _root_cause_opening(entities: Entities) -> list[PlannedStep]:
    """Playbook steps 1 to 4: peers, seasonality, then the bridge and breakdown."""
    target, baseline = entities.target, entities.baseline
    assert target is not None and baseline is not None
    filters = _filters_arg(entities)
    steps = [
        PlannedStep(
            tool="compare_periods",
            args={
                "metric": "net_revenue",
                "period_a": _period_arg(baseline),
                "period_b": _period_arg(target),
                "group_by": "region",
            },
            why="Check whether peer regions moved the same way.",
        )
    ]
    if entities.last_year_target is not None:
        steps.append(
            PlannedStep(
                tool="compare_periods",
                args={
                    "metric": "net_revenue",
                    "period_a": _period_arg(entities.last_year_target),
                    "period_b": _period_arg(target),
                    "group_by": "region",
                },
                why="Compare with the same period last year, across regions.",
            )
        )
    if entities.last_year_target is not None and entities.last_year_baseline is not None:
        steps.append(
            PlannedStep(
                tool="compare_periods",
                args={
                    "metric": "net_revenue",
                    "period_a": _period_arg(entities.last_year_baseline),
                    "period_b": _period_arg(entities.last_year_target),
                    "filters": filters,
                },
                why="Check whether the same two periods moved this way last year, which would suggest seasonality.",
            )
        )
    steps.append(
        PlannedStep(
            tool="decompose_change",
            args={
                "period_a": _period_arg(baseline),
                "period_b": _period_arg(target),
                "filters": filters,
                "dimensions": ["product", "channel", "customer"],
                "top_n": DECOMPOSE_TOP_N,
            },
            why="Split the change into gross, discount and refund effects, and find where it happened.",
        )
    )
    return steps


def _decomposition(calls: Sequence[ToolCall]) -> ToolCall | None:
    return next((call for call in calls if call.ok and call.tool == "decompose_change"), None)


def _contributions(call: ToolCall, dimension: str) -> list[dict[str, Any]]:
    assert call.result is not None
    for item in call.result["decompositions"]:
        if item["dimension"] == dimension:
            return [row for row in item["contributions"] if row["group"] != _OTHER_GROUP]
    return []


def _falling(call: ToolCall, dimension: str, limit: int) -> list[dict[str, Any]]:
    rows = [row for row in _contributions(call, dimension) if row["change"] < 0]
    return sorted(rows, key=lambda row: row["change"])[:limit]


def next_steps(intent: str, entities: Entities, calls: Sequence[ToolCall]) -> list[PlannedStep]:
    """After the breakdown, look for separate evidence of a cause for each large movement (playbook step 4)."""
    decomposition = _decomposition(calls)
    if intent != "root_cause" or decomposition is None or any(call.tool == "run_sql" for call in calls):
        return []
    if entities.target is None or entities.baseline is None:
        return []
    return _evidence_steps(entities, decomposition)


def _evidence_steps(entities: Entities, decomposition: ToolCall) -> list[PlannedStep]:
    target, baseline = entities.target, entities.baseline
    assert target is not None and baseline is not None
    steps = []
    products = [row["group"] for row in _falling(decomposition, "product", TOP_PRODUCTS_FOR_STOCK)]
    if products:
        steps.append(
            PlannedStep(
                tool="run_sql",
                args={
                    "query": "SELECT i.product_id, COUNT(*) AS zero_stock_weeks, MIN(i.week_start) AS first_week, "
                    "MAX(i.week_start) AS last_week, SUM((SELECT COUNT(*) FROM order_items oi JOIN orders o "
                    "ON o.order_id = oi.order_id WHERE oi.product_id = i.product_id AND o.region_id = i.region_id "
                    "AND o.status = 'completed' AND o.order_date BETWEEN i.week_start "
                    "AND date(i.week_start, '+6 days'))) AS lines_sold_in_zero_weeks "
                    "FROM inventory_weekly i JOIN regions r ON r.region_id = i.region_id "
                    f"WHERE i.stock_on_hand = 0 AND i.week_start BETWEEN '{target.start}' AND '{target.end}' "
                    f"AND i.product_id IN ({_in_list(products)}){_region_clause(entities, 'r')} GROUP BY i.product_id"
                },
                why="Did the products that fell run out of stock, and did sales stop in those weeks?",
            )
        )
    by_refund = sorted(_contributions(decomposition, "product"), key=lambda row: row["refund_effect"])[
        :TOP_PRODUCTS_FOR_RETURNS
    ]
    refund_products = [row["group"] for row in by_refund if row["refund_effect"] < 0]
    if refund_products:
        steps.append(
            PlannedStep(
                tool="run_sql",
                args={
                    "query": "SELECT x.product_id, x.reason, "
                    f"SUM(CASE WHEN o.order_date BETWEEN '{baseline.start}' AND '{baseline.end}' THEN 1 ELSE 0 END) "
                    "AS returns_a, "
                    f"SUM(CASE WHEN o.order_date BETWEEN '{target.start}' AND '{target.end}' THEN 1 ELSE 0 END) "
                    "AS returns_b FROM returns x JOIN orders o ON o.order_id = x.order_id "
                    "JOIN regions r ON r.region_id = o.region_id "
                    f"WHERE x.product_id IN ({_in_list(refund_products)}){_region_clause(entities, 'r')} "
                    "GROUP BY x.product_id, x.reason"
                },
                why="Did return reasons change for the products with the largest refund effect?",
            )
        )
    customers = [row["group"] for row in _falling(decomposition, "customer", TOP_CUSTOMERS)]
    if customers:
        steps.append(
            PlannedStep(
                tool="run_sql",
                args={
                    "query": "SELECT customer_id, MAX(order_date) AS last_order, COUNT(*) AS orders FROM orders "
                    f"WHERE status = 'completed' AND customer_id IN ({_in_list(customers)}) GROUP BY customer_id"
                },
                why="Did the customers that fell stop ordering?",
            )
        )
    region_filter = (
        f" AND (c.region_id IS NULL OR r.region_name = '{entities.regions[0]}')" if len(entities.regions) == 1 else ""
    )
    steps.append(
        PlannedStep(
            tool="run_sql",
            args={
                "query": "SELECT c.campaign_id, c.campaign_name, c.discount_pct, c.start_date, c.end_date "
                "FROM campaigns c LEFT JOIN regions r ON r.region_id = c.region_id "
                f"WHERE c.end_date >= '{baseline.start}' AND c.end_date < '{target.start}'{region_filter}"
            },
            why="Did a campaign end between the two periods?",
        )
    )
    return steps


def inr(value: float) -> str:
    amount = abs(value)
    return f"₹{amount / 1e6:,.2f}M" if amount >= 1e6 else f"₹{amount:,.0f}"


def _percent(value: float) -> str:
    return f"{abs(value):.2f}%"


def _direction(value: float) -> str:
    return "fell" if value < 0 else "rose"


def _sql_with_column(calls: Sequence[ToolCall], column: str) -> ToolCall | None:
    for call in calls:
        if call.ok and call.tool == "run_sql" and call.result and column in call.result["columns"]:
            return call
    return None


def _sql_rows(call: ToolCall) -> list[dict[str, Any]]:
    assert call.result is not None
    return [dict(zip(call.result["columns"], row)) for row in call.result["rows"]]


def _comparison(calls: Sequence[ToolCall], period_a: NamedPeriod | None, grouped: bool) -> ToolCall | None:
    if period_a is None:
        return None
    for call in calls:
        if call.ok and call.tool == "compare_periods" and call.result:
            same_start = call.result["period_a"]["start"] == period_a.start.isoformat()
            if same_start and bool(call.result["group_by"]) == grouped:
                return call
    return None


def _region_row(call: ToolCall, region: str | None) -> dict[str, Any]:
    assert call.result is not None
    if region:
        for row in call.result["rows"]:
            if row["group"] == region:
                return row
    return call.result["total"]


def _subject(entities: Entities, metric: str = "net_revenue") -> str:
    label = METRIC_LABELS[metric]
    return f"{entities.regions[0]} {label.lower()}" if len(entities.regions) == 1 else label


def _context_findings(entities: Entities, calls: Sequence[ToolCall]) -> list[Finding]:
    """Playbook steps 1 and 2: how big the change is, and whether it is local and new."""
    region = entities.regions[0] if len(entities.regions) == 1 else None
    assert entities.target is not None and entities.baseline is not None
    findings = []
    peers = _comparison(calls, entities.baseline, grouped=True)
    if peers and peers.evidence_id:
        row = _region_row(peers, region)
        if row["pct_change"] is not None:
            findings.append(
                Finding(
                    claim=f"{_subject(entities)} {_direction(row['change'])} {_percent(row['pct_change'])}, from "
                    f"{inr(row['value_a'])} in {entities.baseline.label} to {inr(row['value_b'])} in "
                    f"{entities.target.label}.",
                    evidence=[peers.evidence_id],
                )
            )
        others = (
            [item for item in peers.result["rows"] if item["group"] not in (region, "unassigned")] if region else []
        )
        if others and all(item["pct_change"] is not None for item in others):
            changes = ", ".join(
                f"{item['group']} {_direction(item['change'])} {_percent(item['pct_change'])}" for item in others
            )
            findings.append(Finding(claim=f"Over the same periods, {changes}.", evidence=[peers.evidence_id]))
    seasonal = _comparison(calls, entities.last_year_baseline, grouped=False)
    if seasonal and seasonal.evidence_id and seasonal.result and seasonal.result["total"]["pct_change"] is not None:
        total = seasonal.result["total"]
        findings.append(
            Finding(
                claim=f"Between the same two periods a year earlier, {_subject(entities)} "
                f"{_direction(total['change'])} {_percent(total['pct_change'])}, so a change in this direction can "
                "be partly seasonal.",
                evidence=[seasonal.evidence_id],
            )
        )
    yearly = _comparison(calls, entities.last_year_target, grouped=True)
    if yearly and yearly.evidence_id:
        row = _region_row(yearly, region)
        if row["pct_change"] is not None:
            findings.append(
                Finding(
                    claim=f"Compared with {entities.last_year_target.label}, {_subject(entities)} in "
                    f"{entities.target.label} {_direction(row['change'])} {_percent(row['pct_change'])}.",
                    evidence=[yearly.evidence_id],
                )
            )
    return findings


def _seasonal_finding(entities: Entities, calls: Sequence[ToolCall]) -> Finding | None:
    """Seasonal means it moved the same way last year and is about level with last year (playbook step 1)."""
    region = entities.regions[0] if len(entities.regions) == 1 else None
    peers = _comparison(calls, entities.baseline, grouped=True)
    seasonal = _comparison(calls, entities.last_year_baseline, grouped=False)
    yearly = _comparison(calls, entities.last_year_target, grouped=True)
    if not (peers and seasonal and yearly and peers.evidence_id and seasonal.evidence_id and yearly.evidence_id):
        return None
    now, before = _region_row(peers, region), seasonal.result["total"]
    against_last_year = _region_row(yearly, region)["pct_change"]
    if None in (now["change"], before["change"], before["pct_change"], against_last_year):
        return None
    same_direction = (now["change"] < 0) == (before["change"] < 0)
    if not same_direction or abs(against_last_year) > SEASONAL_YEAR_ON_YEAR_BAND_PCT:
        return None
    return Finding(
        claim=f"This looks seasonal, not an anomaly: the same move happened a year earlier "
        f"({_percent(before['pct_change'])}), and the level differs from last year by only "
        f"{_percent(against_last_year)}.",
        evidence=[seasonal.evidence_id, yearly.evidence_id],
    )


def _bridge_finding(decomposition: ToolCall) -> Finding:
    assert decomposition.result is not None and decomposition.evidence_id is not None
    total = decomposition.result["total"]
    return Finding(
        claim=f"The change of {inr(total['change'])} splits into a gross revenue effect of "
        f"{inr(total['gross_effect'])} ({_direction(total['gross_effect'])}), a discount effect of "
        f"{inr(total['discount_effect'])} "
        f"({'lower discounts' if total['discount_effect'] >= 0 else 'higher discounts'}) and a refund effect of "
        f"{inr(total['refund_effect'])} ({'lower refunds' if total['refund_effect'] >= 0 else 'higher refunds'}).",
        evidence=[decomposition.evidence_id],
    )


def _stock_findings(decomposition: ToolCall, calls: Sequence[ToolCall], explained: set[str]) -> list[Finding]:
    stock = _sql_with_column(calls, "zero_stock_weeks")
    if stock is None or stock.evidence_id is None or decomposition.evidence_id is None:
        return []
    changes = {row["group"]: row for row in _contributions(decomposition, "product")}
    findings = []
    for row in _sql_rows(stock):
        product = row["product_id"]
        # Stock records can read zero while sales continue, so zero stock alone is not evidence of a stockout.
        if product in changes and row["lines_sold_in_zero_weeks"] == 0:
            explained.add(product)
            findings.append(
                Finding(
                    claim=f"Stockout: {product} had {row['zero_stock_weeks']} zero-stock weeks, with week starts from "
                    f"{row['first_week']} to {row['last_week']} and no sales in those weeks, and its net revenue "
                    f"{_direction(changes[product]['change'])} {inr(changes[product]['change'])}.",
                    evidence=[stock.evidence_id, decomposition.evidence_id],
                )
            )
    return findings


def _campaign_findings(entities: Entities, decomposition: ToolCall, calls: Sequence[ToolCall]) -> list[Finding]:
    campaigns = _sql_with_column(calls, "campaign_id")
    if campaigns is None or campaigns.evidence_id is None or decomposition.evidence_id is None:
        return []
    assert entities.target is not None and decomposition.result is not None
    total = decomposition.result["total"]
    return [
        Finding(
            claim=f"Campaign end: {row['campaign_id']} ({row['discount_pct']:g}% discount) ended on {row['end_date']}, "
            f"before {entities.target.label} began. Over the same change, gross revenue "
            f"{_direction(total['gross_effect'])} {inr(total['gross_effect'])} and the discount effect was "
            f"{inr(total['discount_effect'])}. The data shows the timing, not how much of the fall the campaign "
            "caused.",
            evidence=[campaigns.evidence_id, decomposition.evidence_id],
        )
        for row in _sql_rows(campaigns)
    ]


def _customer_findings(entities: Entities, decomposition: ToolCall, calls: Sequence[ToolCall]) -> list[Finding]:
    last_orders = _sql_with_column(calls, "last_order")
    if last_orders is None or last_orders.evidence_id is None or decomposition.evidence_id is None:
        return []
    assert entities.target is not None
    changes = {row["group"]: row for row in _contributions(decomposition, "customer")}
    findings = []
    for row in _sql_rows(last_orders):
        customer = row["customer_id"]
        stopped = row["last_order"] < entities.target.start.isoformat()
        if stopped and customer in changes:
            findings.append(
                Finding(
                    claim=f"Lost customer: {customer} placed no completed orders after {row['last_order']}, and its "
                    f"net revenue {_direction(changes[customer]['change'])} {inr(changes[customer]['change'])}.",
                    evidence=[last_orders.evidence_id, decomposition.evidence_id],
                )
            )
    return findings


def _return_findings(decomposition: ToolCall, calls: Sequence[ToolCall], explained: set[str]) -> list[Finding]:
    returns = _sql_with_column(calls, "returns_b")
    if returns is None or returns.evidence_id is None or decomposition.evidence_id is None:
        return []
    changes = {row["group"]: row for row in _contributions(decomposition, "product")}
    findings = []
    for row in _sql_rows(returns):
        spiked = row["returns_b"] >= MIN_RETURNS_FOR_SPIKE and row["returns_b"] >= RETURN_SPIKE_RATIO * row["returns_a"]
        product = row["product_id"]
        if spiked and product in changes:
            explained.add(product)
            findings.append(
                Finding(
                    claim=f"Returns spike: {product} returns with reason '{row['reason']}' rose from "
                    f"{row['returns_a']} to {row['returns_b']}, and its refund effect on net revenue was "
                    f"{inr(changes[product]['refund_effect'])}.",
                    evidence=[returns.evidence_id, decomposition.evidence_id],
                )
            )
    return findings


def _unexplained_finding(decomposition: ToolCall, explained: set[str]) -> Finding | None:
    rows = [row for row in _falling(decomposition, "product", TOP_PRODUCTS_FOR_STOCK) if row["group"] not in explained]
    if not rows or decomposition.evidence_id is None:
        return None
    listed = ", ".join(f"{row['group']} ({inr(row['change'])})" for row in rows[:TOP_UNEXPLAINED])
    return Finding(
        claim=f"No cause found: {listed} also fell, but the stock and return checks found no evidence for them. "
        "A large fall alone does not prove a cause, and it can be ordinary variation.",
        evidence=[decomposition.evidence_id],
    )


def _root_cause_draft(entities: Entities, calls: Sequence[ToolCall]) -> Draft:
    decomposition = _decomposition(calls)
    findings = _context_findings(entities, calls)
    seasonal = _seasonal_finding(entities, calls)
    if seasonal:
        findings.append(seasonal)
    causes: list[Finding] = []
    if decomposition is not None:
        findings.append(_bridge_finding(decomposition))
        explained: set[str] = set()
        causes = [
            *_stock_findings(decomposition, calls, explained),
            *_campaign_findings(entities, decomposition, calls),
            *_customer_findings(entities, decomposition, calls),
            *_return_findings(decomposition, calls, explained),
        ]
        findings += causes
        unexplained = _unexplained_finding(decomposition, explained)
        if unexplained:
            findings.append(unexplained)
    headline = findings[0].claim if findings else "The tools returned no usable results."
    verdict = f" {seasonal.claim}" if seasonal else ""
    if not causes:
        return Draft(summary=f"{headline}{verdict} No cause has separate supporting evidence.", findings=findings)
    labels = "; ".join(_cause_label(finding) for finding in causes)
    summary = f"{headline}{verdict} Separate evidence supports: {labels}. The rest of the change is not attributed."
    return Draft(summary=summary, findings=findings)


def _cause_label(finding: Finding) -> str:
    """'Stockout: P-99 had...' becomes 'stockout (P-99)'."""
    kind, _, rest = finding.claim.partition(": ")
    return f"{kind.lower()} ({rest.split()[0]})"


def _metric_value(metric: str, value: float | None) -> str:
    if value is None:
        return "no data"
    if metric in ("gross_revenue", "net_revenue"):
        return inr(value)
    if metric == "aov":
        return f"₹{value:,.2f}"
    if metric == "return_rate":
        return f"{value * 100:.2f}%"
    return f"{value:,.0f}"


def _first_ok(calls: Sequence[ToolCall], tool: str) -> ToolCall | None:
    return next((call for call in calls if call.ok and call.tool == tool and call.result), None)


def _kpi_draft(entities: Entities, calls: Sequence[ToolCall]) -> Draft | None:
    call = _first_ok(calls, "compute_metric")
    if call is None:
        return None
    assert call.result is not None and call.evidence_id is not None
    metric = call.result["metric"]
    label = entities.target.label if entities.target else "the period"
    claim = f"{_subject(entities, metric)} in {label} was {_metric_value(metric, call.result['value'])}."
    if call.result["unassigned_value"] is not None:
        claim += (
            f" Orders with no region, reported separately: {_metric_value(metric, call.result['unassigned_value'])}."
        )
    findings = [Finding(claim=claim, evidence=[call.evidence_id])]
    rows = sorted(call.result["rows"], key=lambda row: -abs(row["value"] or 0))
    if rows:
        listed = ", ".join(
            f"{row['group']} {_metric_value(metric, row['value'])}" for row in rows[:TOP_PRODUCTS_FOR_STOCK]
        )
        findings.append(Finding(claim=f"By {call.result['group_by']}: {listed}.", evidence=[call.evidence_id]))
    return Draft(summary=claim, findings=findings)


def _comparison_draft(entities: Entities, calls: Sequence[ToolCall]) -> Draft | None:
    call = _first_ok(calls, "compare_periods")
    if call is None or entities.target is None or entities.baseline is None:
        return None
    assert call.result is not None and call.evidence_id is not None
    metric, total = call.result["metric"], call.result["total"]
    claim = (
        f"{_subject(entities, metric)} was {_metric_value(metric, total['value_a'])} in {entities.baseline.label} and "
        f"{_metric_value(metric, total['value_b'])} in {entities.target.label}"
    )
    if total["pct_change"] is not None:
        claim += f", which {_direction(total['change'])} {_percent(total['pct_change'])}"
    findings = [Finding(claim=f"{claim}.", evidence=[call.evidence_id])]
    rows = [row for row in call.result["rows"] if row["pct_change"] is not None]
    if rows:
        listed = ", ".join(
            f"{row['group']} {_direction(row['change'])} {_percent(row['pct_change'])}"
            for row in sorted(rows, key=lambda row: -abs(row["change"]))[:TOP_PRODUCTS_FOR_STOCK]
        )
        findings.append(Finding(claim=f"By {call.result['group_by']}: {listed}.", evidence=[call.evidence_id]))
    return Draft(summary=f"{claim}.", findings=findings)


def _definition_draft(calls: Sequence[ToolCall]) -> Draft | None:
    call = next(
        (item for item in calls if item.ok and item.tool == "lookup_glossary" and item.result and item.result["hits"]),
        None,
    )
    if call is None:
        return None
    assert call.result is not None
    hit = call.result["hits"][0]
    return Draft(
        summary=f"{hit['title']}: {hit['text'][:MAX_ANSWER_CHARS]}",
        findings=[Finding(claim=hit["text"][:MAX_ANSWER_CHARS], evidence=[hit["citation"]])],
        citations=[hit["citation"]],
    )


def template_draft(intent: str, entities: Entities, calls: Sequence[ToolCall]) -> Draft | None:
    """Write an answer from tool results alone, so every number comes straight from a tool.

    Returns None when the results do not include what the question needs, which can happen when an LLM run fails
    partway. The caller reports that instead of guessing.
    """
    if intent == "definition":
        return _definition_draft(calls)
    if intent == "kpi_lookup":
        return _kpi_draft(entities, calls)
    if intent == "comparison":
        return _comparison_draft(entities, calls)
    if entities.target is None or entities.baseline is None:
        return None
    return _root_cause_draft(entities, calls)
