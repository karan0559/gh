"""The no-LLM path: a fixed plan and a template answer, used when the LLM is unavailable or turned off.

It follows the analysis playbook and holds no knowledge of any finding. Which states and sellers it names comes only
from earlier tool results, and every number in a template is copied from a result, so the verifier can check it.
Descriptive rules report observed hand-over and transit measures using the population defined by the tool.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Sequence
from typing import Any

from agent.entities import Entities, NamedPeriod, is_state_gap
from agent.registry import ToolCall
from agent.schemas import Draft, Finding, PlannedStep
from tools.dataset import STATE_NAMES
from tools.metrics import METRICS

TOP_ROWS = 8
SELLER_TOP_N = 5
MAX_ANSWER_CHARS = 900
SEASONAL_YEAR_ON_YEAR_BAND_PCT = 5.0
CONCENTRATED_SHARE_PCT = 25.0  # one group holding more than this share of a change counts as concentrated
METRIC_LABELS = {
    "late_delivery_rate": "Late-delivery rate",
    "on_time_rate": "On-time rate",
    "avg_days_late": "Average days late",
    "avg_delivery_days": "Average delivery time",
    "avg_review_score": "Average review score",
    "low_review_rate": "Low-review rate",
    "cancellation_rate": "Cancellation rate",
    "order_count": "Order count",
    "delivered_orders": "Delivered orders",
    "gmv": "GMV",
    "freight_share": "Freight share",
    "late_hand_over_rate": "Late hand-over rate",
}
GROUP_LABELS = {
    "customer_state": "customer state",
    "seller": "seller",
    "seller_state": "seller state",
    "month": "month",
    "quarter": "quarter",
    "lateness": "delivery outcome",
    "destination": "destination",
    "category": "category",
}
CAVEAT = (
    "These results show where and when lateness differs, not why: the data does not record causes such as carrier "
    "capacity, weather or strikes."
)


# ---------------------------------------------------------------------------------------------------- plans


def _period_arg(period: NamedPeriod) -> dict[str, str]:
    return {"start": period.start.isoformat(), "end": period.end.isoformat()}


def _filters_arg(entities: Entities) -> dict[str, Any]:
    return entities.filters().model_dump(exclude_none=True)


def _is_rate(metric: str) -> bool:
    return METRICS[metric].denominator is not None


def _metric(entities: Entities) -> str:
    return entities.metric or "late_delivery_rate"


def _stage_step(entities: Entities, period: NamedPeriod, why: str, group_by: str | None = None) -> PlannedStep:
    args: dict[str, Any] = {"period": _period_arg(period), "filters": _filters_arg(entities)}
    if group_by:
        args["group_by"] = group_by
    if len(entities.states) > 1:
        args["states"] = entities.states
    if entities.min_delivered:
        args["min_delivered"] = entities.min_delivered
    return PlannedStep(tool="check_delivery_stage", args=args, why=why)


def first_steps(intent: str, entities: Entities, question: str) -> list[PlannedStep]:
    """The opening steps for each kind of question."""
    if intent == "definition":
        return [PlannedStep(tool="lookup_glossary", args={"term": question}, why="Find the definition.")]
    if entities.target is None:
        return []
    if intent == "kpi_lookup" or (intent == "comparison" and len(entities.states) > 1 and len(entities.periods) == 1):
        return _lookup_steps(entities)
    if is_state_gap(intent, entities):
        return _state_gap_steps(entities)
    if entities.baseline is None:
        return []
    if intent == "comparison":
        group_by = entities.group_by or ("customer_state" if len(entities.states) > 1 else None)
        args: dict[str, Any] = {
            "metric": _metric(entities),
            "period_a": _period_arg(entities.baseline),
            "period_b": _period_arg(entities.target),
            "filters": _filters_arg(entities),
        }
        if group_by:
            args["group_by"] = group_by
        if entities.upload_dimensions is not None and group_by:
            overall = {key: value for key, value in args.items() if key != "group_by"}
            return [
                PlannedStep(tool="compare_periods", args=overall, why="Compare the overall periods."),
                PlannedStep(tool="compare_periods", args=args, why="Compare each group."),
            ]
        return [PlannedStep(tool="compare_periods", args=args, why="Compare the two periods.")]
    return _root_cause_opening(entities)


def _lookup_steps(entities: Entities) -> list[PlannedStep]:
    assert entities.target is not None
    group_by = entities.group_by or ("customer_state" if len(entities.states) > 1 else None)
    filters = {} if len(entities.states) > 1 else _filters_arg(entities)
    args: dict[str, Any] = {"metric": _metric(entities), "period": _period_arg(entities.target), "filters": filters}
    if group_by:
        args["group_by"] = group_by
    if entities.min_delivered:
        args["min_delivered"] = entities.min_delivered
    steps = [PlannedStep(tool="compute_metric", args=args, why="Look up the metric.")]
    if entities.stage:
        stage_group = group_by if group_by in ("customer_state", "seller", "seller_state") else None
        steps.append(_stage_step(entities, entities.target, "Find where late orders lose time.", stage_group))
    return steps


def _state_gap_steps(entities: Entities) -> list[PlannedStep]:
    assert entities.target is not None
    metric = _metric(entities)
    return [
        PlannedStep(
            tool="compute_metric",
            args={"metric": metric, "period": _period_arg(entities.target), "group_by": "customer_state"},
            why="Size the gap between the states.",
        ),
        _stage_step(
            entities, entities.target, "Compare seller hand-over and transit for these states.", "customer_state"
        ),
    ]


def _root_cause_opening(entities: Entities) -> list[PlannedStep]:
    """Playbook steps 1 to 3: size and season, where it happened, and the delivery stage."""
    target, baseline = entities.target, entities.baseline
    assert target is not None and baseline is not None
    metric, filters = _metric(entities), _filters_arg(entities)
    steps = [
        PlannedStep(
            tool="compare_periods",
            args={
                "metric": metric,
                "period_a": _period_arg(baseline),
                "period_b": _period_arg(target),
                "filters": filters,
            },
            why="Size the change.",
        )
    ]
    if entities.last_year_target is not None:
        steps.append(
            PlannedStep(
                tool="compare_periods",
                args={
                    "metric": metric,
                    "period_a": _period_arg(entities.last_year_target),
                    "period_b": _period_arg(target),
                    "filters": filters,
                },
                why="Compare with the same period a year earlier.",
            )
        )
    if entities.last_year_target is not None and entities.last_year_baseline is not None:
        steps.append(
            PlannedStep(
                tool="compare_periods",
                args={
                    "metric": metric,
                    "period_a": _period_arg(entities.last_year_baseline),
                    "period_b": _period_arg(entities.last_year_target),
                    "filters": filters,
                },
                why="Did the same two periods move this way a year earlier? That would suggest seasonality.",
            )
        )
    pair = {"period_a": _period_arg(baseline), "period_b": _period_arg(target), "filters": filters}
    if entities.upload_dimensions is not None:
        for upload_dimension in entities.upload_dimensions:
            if _is_rate(metric):
                steps.append(
                    PlannedStep(
                        tool="explain_rate_change",
                        args={"metric": metric, **pair, "dimension": upload_dimension},
                        why=f"Measure each {upload_dimension}'s contribution to the change.",
                    )
                )
            else:
                steps.append(
                    PlannedStep(
                        tool="compare_periods",
                        args={"metric": metric, **pair, "group_by": upload_dimension},
                        why=f"Compare results by {upload_dimension}.",
                    )
                )
        return steps
    if not _is_rate(metric):
        steps.append(
            PlannedStep(
                tool="compare_periods",
                args={"metric": metric, **pair, "group_by": "customer_state"},
                why="Find which states the change came from.",
            )
        )
        return steps
    dimensions = ["seller"] if entities.states else ["customer_state", "seller"]
    for dimension in dimensions:
        args: dict[str, Any] = {"metric": metric, **pair, "dimension": dimension}
        if dimension == "seller":
            args["top_n"] = SELLER_TOP_N
        steps.append(
            PlannedStep(tool="explain_rate_change", args=args, why=f"Split the change by {GROUP_LABELS[dimension]}.")
        )
    steps.append(_stage_step(entities, baseline, "Hand-over and transit before the change."))
    steps.append(_stage_step(entities, target, "Hand-over and transit after the change."))
    return steps


def playbook_comparisons(entities: Entities) -> list[PlannedStep]:
    """Playbook step 1 (the change, last year, the same two periods last year). An LLM run gets these from code,
    because on 17 Nov the model compared the wrong periods and called a seasonal dip 'not seasonal'."""
    if is_state_gap("root_cause", entities):
        return _state_gap_steps(entities)
    if entities.target is None or entities.baseline is None:
        return []
    return [step for step in _root_cause_opening(entities) if step.tool == "compare_periods"][:3]


def next_steps(intent: str, entities: Entities, calls: Sequence[ToolCall]) -> list[PlannedStep]:
    """Finish the playbook: any opening step that has not run yet. When an LLM stops partway, code completes it."""
    if entities.upload_dimensions is not None and intent != "root_cause":
        import_steps = first_steps(intent, entities, "")
        if (
            intent == "kpi_lookup"
            and entities.group_by
            and any(
                call.tool == "compute_metric" and not call.ok and call.args.get("group_by") == entities.group_by
                for call in calls
            )
        ):
            import_steps = _lookup_steps(entities.model_copy(update={"group_by": None}))
        return [
            step
            for step in import_steps
            if not _covered(step, calls)
            and all(_step_key(call.tool, call.args) != _step_key(step.tool, step.args) for call in calls)
        ]
    if intent != "root_cause" or entities.target is None:
        return []
    opening = _state_gap_steps(entities) if is_state_gap(intent, entities) else None
    if opening is None:
        if entities.baseline is None:
            return []
        opening = _root_cause_opening(entities)
    ran = {_step_key(call.tool, call.args) for call in calls}
    return [step for step in opening if _step_key(step.tool, step.args) not in ran and not _covered(step, calls)]


def _step_key(tool: str, args: dict[str, Any]) -> str:
    return json.dumps([tool, args], sort_keys=True, default=str)


def _covered(step: PlannedStep, calls: Sequence[ToolCall]) -> bool:
    """Whether a successful call already answers this step, whatever its exact optional arguments were."""
    for call in calls:
        if not (call.ok and call.result and call.tool == step.tool):
            continue
        result, args = call.result, step.args
        if "period_a" in args:
            same = (
                result["period_a"]["start"] == args["period_a"]["start"]
                and result["period_b"]["end"] == args["period_b"]["end"]
            )
            if same and result.get("dimension", result.get("group_by")) == args.get("dimension", args.get("group_by")):
                return True
        elif "period" in args and result["period"]["start"] == args["period"]["start"]:
            if result["period"]["end"] == args["period"]["end"] and result.get("group_by") == args.get("group_by"):
                return True
    return False


# ---------------------------------------------------------------------------------------------------- formatting


def fixed(value: float, minimum_decimals: int = 2) -> str:
    """Enough decimals that the rounding stays within the verifier's 0.5% tolerance: 0.31 is too coarse for
    0.312, so small effects get 3 or 4 decimals while 4.5005 still prints as 4.50."""
    size = abs(value)
    decimals = minimum_decimals if size == 0 else max(minimum_decimals, math.ceil(2 - math.log10(size)))
    return f"{abs(value):,.{min(decimals, 6)}f}"


def signed(value: float) -> str:
    return f"{'+' if value >= 0 else '-'}{fixed(value)}"


def brl(value: float) -> str:
    amount = abs(value)
    return f"R${amount / 1e6:,.2f}M" if amount >= 1e6 else f"R${amount:,.2f}"


def value_text(metric: str, value: float | None) -> str:
    if value is None:
        return "no data"
    unit = METRICS[metric].unit
    if unit == "percent":
        return f"{fixed(value)}%"
    if unit == "days":
        return f"{fixed(value)} days"
    if unit == "score":
        return fixed(value, 3)
    if unit == "brl":
        return brl(value)
    return f"{value:,.0f}"


def change_text(metric: str, change: float) -> str:
    unit = METRICS[metric].unit
    direction = "up" if change > 0 else "down"
    if unit == "percent":
        return f"{direction} {fixed(change)} percentage points"
    if unit == "days":
        return f"{direction} {fixed(change)} days"
    if unit == "score":
        return f"{direction} {fixed(change, 3)}"
    if unit == "brl":
        return f"{direction} {brl(change)}"
    return f"{direction} {abs(change):,.0f}"


def _state_label(code: str) -> str:
    return f"{code} ({STATE_NAMES[code]})" if code in STATE_NAMES else code


def _group_label(group_by: str | None, group: str) -> str:
    if group_by == "customer_state" or group_by == "seller_state":
        return _state_label(group)
    if group_by == "lateness":
        return {"late": "late orders", "on_time": "on-time orders", "not_delivered": "orders not delivered"}.get(
            group, group
        )
    return group


def _base(metric: str) -> str:
    """Which count a metric is measured over: delivered orders for delivery measures, all orders otherwise."""
    return "delivered" if METRICS[metric].denominator == "SUM(is_delivered)" or metric == "gmv" else "orders"


def _scope(entities: Entities, metric: str) -> str:
    label = METRIC_LABELS[metric]
    if len(entities.states) == 1:
        return f"{label} for {_state_label(entities.states[0])}"
    if len(entities.seller_ids) == 1:
        return f"{label} for seller {entities.seller_ids[0]}"
    return label


def _first_ok(calls: Sequence[ToolCall], tool: str, **match: Any) -> ToolCall | None:
    for call in calls:
        if call.ok and call.tool == tool and call.result and all(call.result.get(k) == v for k, v in match.items()):
            return call
    return None


def _comparison(calls: Sequence[ToolCall], a: NamedPeriod | None, b: NamedPeriod | None) -> ToolCall | None:
    """The ungrouped comparison of exactly these two periods."""
    if a is None or b is None:
        return None
    for call in calls:
        if call.ok and call.tool == "compare_periods" and call.result and call.result["group_by"] is None:
            if (
                call.result["period_a"]["start"] == a.start.isoformat()
                and call.result["period_b"]["end"] == b.end.isoformat()
            ):
                return call
    return None


def _stage_for(calls: Sequence[ToolCall], period: NamedPeriod) -> ToolCall | None:
    for call in calls:
        if call.ok and call.tool == "check_delivery_stage" and call.result:
            if (
                call.result["period"]["start"] == period.start.isoformat()
                and call.result["period"]["end"] == period.end.isoformat()
            ):
                return call
    return None


# ---------------------------------------------------------------------------------------------------- drafts


def _kpi_draft(entities: Entities, calls: Sequence[ToolCall]) -> Draft | None:
    call = _first_ok(calls, "compute_metric")
    if call is None or call.result is None or call.evidence_id is None:
        return None
    result, label = call.result, (entities.target.label if entities.target else "the period")
    metric, group_by = result["metric"], result["group_by"]
    base = _base(metric)
    count = result["delivered"] if base == "delivered" else result["orders"]
    claim = (
        f"{_scope(entities, metric)} in {label} was {value_text(metric, result['value'])}, across {count:,} "
        f"{'delivered orders' if base == 'delivered' else 'orders'}."
    )
    if entities.upload_dimensions is not None and entities.group_by and group_by is None:
        claim += " The requested breakdown was unavailable, so this figure covers all matching orders."
    findings = [Finding(claim=claim, evidence=[call.evidence_id])]
    rows = result["rows"]
    if len(entities.states) > 1 and group_by == "customer_state":
        rows = [row for row in rows if row["group"] in entities.states] or rows
    if rows:
        listed = "; ".join(
            f"{_group_label(group_by, row['group'])} {value_text(metric, row['value'])} "
            f"({row[base]:,} {'delivered' if base == 'delivered' else 'orders'})"
            for row in rows[: 12 if group_by in ("month", "quarter") else TOP_ROWS]
        )
        findings.append(Finding(claim=f"By {GROUP_LABELS[group_by]}: {listed}.", evidence=[call.evidence_id]))
    if result["min_delivered"]:
        findings.append(
            Finding(
                claim=f"Only groups with at least {result['min_delivered']} delivered orders are compared; "
                f"{result['groups_below_minimum']:,} smaller groups are left out.",
                evidence=[call.evidence_id],
            )
        )
    if result.get("grain") == "order_seller":
        findings.append(Finding(claim=result["grain_note"], evidence=[call.evidence_id]))
    findings += _stage_findings(_first_ok(calls, "check_delivery_stage"))
    summary = claim if not rows else f"{claim} {findings[1].claim}"
    return Draft(summary=summary[:MAX_ANSWER_CHARS], findings=findings)


def imported_kpi_findings(entities: Entities, calls: Sequence[ToolCall]) -> list[Finding]:
    """Include the overall KPI and time series for the requested period from matching query results."""
    if entities.upload_dimensions is None or not entities.target or not entities.group_by:
        return []
    scope = {"metric": _metric(entities), "period": _period_arg(entities.target)}
    unfiltered = [
        call
        for call in calls
        if call.ok
        and call.tool == "compute_metric"
        and call.result
        and not call.result.get("no_data")
        and not any(call.result.get("filters", {}).values())
    ]
    grouped = _first_ok(unfiltered, "compute_metric", group_by=entities.group_by, **scope)
    call = grouped or _first_ok(unfiltered, "compute_metric", group_by=None, **scope)
    if not call:
        return []
    draft = _kpi_draft(entities, [call])
    count = 2 if grouped and entities.group_by in ("month", "quarter") else 1
    return draft.findings[:count] if draft else []


def _stage_verdict(row: dict[str, Any]) -> str:
    """Describe recorded late hand-over among the late orders in one group."""
    share = row["late_orders_with_late_hand_over_pct"]
    if share is None:
        return "no late orders were recorded"
    return f"{fixed(share)}% of late orders had a recorded late hand-over at the seller stage"


def _stage_findings(stage: ToolCall | None) -> list[Finding]:
    if stage is None or stage.result is None or stage.evidence_id is None:
        return []
    result, group_by = stage.result, stage.result["group_by"]
    rows = result["rows"][:SELLER_TOP_N] if group_by else [result["total"]]
    findings = []
    for row in rows:
        name = _group_label(group_by, row["group"]) if group_by else "Overall"
        findings.append(
            Finding(
                claim=f"{name} had a {fixed(row['late_pct'])}% late rate among single-seller deliveries. "
                f"For those deliveries, {_stage_verdict(row)}. "
                f"Average carrier leg {fixed(row['avg_carrier_leg_days'])} days "
                f"against {fixed(row['avg_promised_days'])} promised days.",
                evidence=[stage.evidence_id],
            )
        )
    return findings


def _comparison_draft(entities: Entities, calls: Sequence[ToolCall]) -> Draft | None:
    if len(entities.states) > 1 and len(entities.periods) == 1:
        return _kpi_draft(entities, calls)
    call = _comparison(calls, entities.baseline, entities.target) or _first_ok(calls, "compare_periods")
    if call is None or call.result is None or call.evidence_id is None or entities.target is None:
        return None
    assert entities.baseline is not None
    result, metric = call.result, call.result["metric"]
    total = result["total"]
    claim = (
        f"{_scope(entities, metric)} was {value_text(metric, total['value_a'])} in {entities.baseline.label} and "
        f"{value_text(metric, total['value_b'])} in {entities.target.label}"
    )
    if total["change"] is not None:
        claim += f", {change_text(metric, total['change'])}"
        if total["pct_change"] is not None and result["unit"] == "percent":
            claim += f" ({fixed(total['pct_change'])}% relative)"
    findings = [Finding(claim=f"{claim}.", evidence=[call.evidence_id])]
    rows = [row for row in result["rows"] if row["change"] is not None]
    if rows and result["group_by"]:
        listed = "; ".join(
            f"{_group_label(result['group_by'], row['group'])} {change_text(metric, row['change'])}"
            for row in rows[:TOP_ROWS]
        )
        findings.append(Finding(claim=f"By {GROUP_LABELS[result['group_by']]}: {listed}.", evidence=[call.evidence_id]))
    return Draft(summary=f"{claim}.", findings=findings)


def _season_findings(entities: Entities, calls: Sequence[ToolCall]) -> list[Finding]:
    findings = []
    yearly = _comparison(calls, entities.last_year_target, entities.target)
    if yearly and yearly.result and yearly.evidence_id and entities.last_year_target and entities.target:
        total, metric = yearly.result["total"], yearly.result["metric"]
        if total["change"] is not None:
            findings.append(
                Finding(
                    claim=f"Against {entities.last_year_target.label} ({value_text(metric, total['value_a'])}), "
                    f"{entities.target.label} is {change_text(metric, total['change'])}.",
                    evidence=[yearly.evidence_id],
                )
            )
    seasonal = seasonal_finding(entities, calls)
    if seasonal:
        findings.append(seasonal)
    return findings


def seasonal_finding(entities: Entities, calls: Sequence[ToolCall]) -> Finding | None:
    """Seasonal means it moved the same way a year earlier and is about level with last year (playbook step 1)."""
    now = _comparison(calls, entities.baseline, entities.target)
    before = _comparison(calls, entities.last_year_baseline, entities.last_year_target)
    yearly = _comparison(calls, entities.last_year_target, entities.target)
    if not (now and before and yearly and now.result and before.result and yearly.result):
        return None
    if not (before.evidence_id and yearly.evidence_id):
        return None
    change_now, change_before = now.result["total"]["change"], before.result["total"]["change"]
    before_pct, against_last_year = before.result["total"]["pct_change"], yearly.result["total"]["pct_change"]
    if None in (change_now, change_before, before_pct, against_last_year):
        return None
    if (change_now < 0) != (change_before < 0) or abs(against_last_year) > SEASONAL_YEAR_ON_YEAR_BAND_PCT:
        return None
    return Finding(
        claim=f"This looks seasonal, not an anomaly: the same move happened a year earlier ({fixed(before_pct)}% "
        f"relative), and the level differs from last year by only {fixed(against_last_year)}%.",
        evidence=[before.evidence_id, yearly.evidence_id],
    )


_DENIES_SEASONAL = re.compile(
    r"\b(?:not|isn['’]t|no)\s+(?:a\s+|an\s+)?(?:seasonal|seasonality)\b|\bnon-?seasonal\b"
    r"|\brules?\s+out\s+season|\bnot\s+(?:due\s+to|caused\s+by|explained\s+by)\s+season",
    re.I,
)


def denies_seasonality(text: str) -> str | None:
    """The phrase in a sentence that says a change is not seasonal, if any."""
    match = _DENIES_SEASONAL.search(text)
    return match[0] if match else None


def _explain_findings(calls: Sequence[ToolCall]) -> list[Finding]:
    findings = []
    for call in calls:
        if not (call.ok and call.tool == "explain_rate_change" and call.result and call.evidence_id):
            continue
        result = call.result
        total, dimension = result["total"], result["dimension"]
        if total["change"] is None:
            continue
        driver = (
            "rates moving within groups"
            if abs(total["rate_effect"]) >= abs(total["mix_effect"])
            else ("orders shifting between groups")
        )
        top = [row for row in result["contributions"] if row["group"] != "all_other"][:3]
        listed = "; ".join(f"{_group_label(dimension, row['group'])} {signed(row['contribution'])}" for row in top)
        share = result["largest_group_share_of_change"]
        spread = (
            f"concentrated: the largest single {GROUP_LABELS[dimension]} accounts for {fixed(share)}% of it"
            if share is not None and share > CONCENTRATED_SHARE_PCT
            else f"spread out: the largest single {GROUP_LABELS[dimension]} accounts for only {fixed(share or 0)}% "
            f"of it, and {result['groups_rising']:,} of {result['groups_total']:,} rose"
        )
        unit = "points" if result["unit"] == "percent" else result["unit"]
        findings.append(
            Finding(
                claim=f"By {GROUP_LABELS[dimension]}, the rate effect was {signed(total['rate_effect'])} {unit} and "
                f"the mix effect {signed(total['mix_effect'])} {unit}, so the change came mostly from {driver}. It is "
                f"{spread}. Largest contributions: {listed}.",
                evidence=[call.evidence_id],
            )
        )
    return findings


def _stage_change_finding(entities: Entities, calls: Sequence[ToolCall]) -> Finding | None:
    if entities.baseline is None or entities.target is None:
        return None
    before, after = _stage_for(calls, entities.baseline), _stage_for(calls, entities.target)
    if not (before and after and before.result and after.result and before.evidence_id and after.evidence_id):
        return None
    a, b = before.result["total"], after.result["total"]
    if a["late_orders_with_late_hand_over_pct"] is None or b["late_orders_with_late_hand_over_pct"] is None:
        return None
    return Finding(
        claim=f"Among single-seller deliveries, recorded late hand-over for late orders was "
        f"{fixed(a['late_orders_with_late_hand_over_pct'])}% in "
        f"{entities.baseline.label} and {fixed(b['late_orders_with_late_hand_over_pct'])}% in {entities.target.label}. "
        f"Average transit times were {fixed(a['avg_carrier_leg_days'])} and {fixed(b['avg_carrier_leg_days'])} days, "
        f"against {fixed(a['avg_promised_days'])} and {fixed(b['avg_promised_days'])} promised days.",
        evidence=[before.evidence_id, after.evidence_id],
    )


def _root_cause_draft(entities: Entities, calls: Sequence[ToolCall]) -> Draft | None:
    if is_state_gap("root_cause", entities):
        return _state_gap_draft(entities, calls)
    headline = _comparison_draft(entities, calls)
    if headline is None:
        return None
    findings = [headline.findings[0], *_season_findings(entities, calls), *_explain_findings(calls)]
    stage = _stage_change_finding(entities, calls)
    if stage:
        findings.append(stage)
    seasonal = seasonal_finding(entities, calls)
    summary = headline.summary
    if seasonal:
        summary += f" {seasonal.claim}"
    elif stage and entities.target:
        after = _stage_for(calls, entities.target)
        assert after is not None and after.result is not None
        summary += f" For single-seller deliveries in {entities.target.label}, {_stage_verdict(after.result['total'])}."
    return Draft(summary=f"{summary} {CAVEAT}"[: MAX_ANSWER_CHARS + len(CAVEAT)], findings=findings)


def _state_gap_draft(entities: Entities, calls: Sequence[ToolCall]) -> Draft | None:
    rates = _first_ok(calls, "compute_metric")
    stage = _first_ok(calls, "check_delivery_stage")
    if rates is None or rates.result is None or rates.evidence_id is None or entities.target is None:
        return None
    metric = rates.result["metric"]
    by_state = {row["group"]: row for row in rates.result["rows"]}
    named = [by_state[state] for state in entities.states if state in by_state]
    if not named:
        return None
    listed = "; ".join(f"{_state_label(row['group'])} {value_text(metric, row['value'])}" for row in named)
    headline = f"{METRIC_LABELS[metric]} over {entities.target.label}: {listed}."
    findings = [Finding(claim=headline, evidence=[rates.evidence_id])]
    summary = headline
    if stage and stage.result and stage.evidence_id:
        stage_rows = {row["group"]: row for row in stage.result["rows"]}
        rows = [stage_rows[state] for state in entities.states if state in stage_rows]
        for row in rows:
            findings.append(
                Finding(
                    claim=f"For single-seller deliveries to {_state_label(row['group'])}, sellers handed over late on "
                    f"{fixed(row['late_hand_over_pct'])}% of orders; the carrier leg averaged "
                    f"{fixed(row['avg_carrier_leg_days'])} days against "
                    f"{fixed(row['avg_promised_days'])} promised days, over an average distance of "
                    f"{row['avg_distance_km']:,.0f} km.",
                    evidence=[stage.evidence_id],
                )
            )
        if len(rows) >= 2:
            summary += f" {_gap_stage_sentence(rows)}"
    findings.append(Finding(claim=CAVEAT, evidence=[rates.evidence_id]))
    return Draft(summary=f"{summary} {CAVEAT}", findings=findings)


def _gap_stage_sentence(rows: list[dict[str, Any]]) -> str:
    """Which stage differs more between the worst and best state. A description, with no new numbers."""
    worst, best = max(rows, key=lambda row: row["late_pct"]), min(rows, key=lambda row: row["late_pct"])
    hand_over_gap = abs(worst["late_hand_over_pct"] - best["late_hand_over_pct"])
    leg_ratio = worst["avg_carrier_leg_days"] / best["avg_carrier_leg_days"] if best["avg_carrier_leg_days"] else 1.0
    if hand_over_gap < 2 and leg_ratio > 1.15:
        return (
            f"In the single-seller sample, late hand-over rates were similar for {worst['group']} and "
            f"{best['group']}. Average transit was longer to {worst['group']}."
        )
    return f"The difference between {worst['group']} and {best['group']} is not confined to one delivery stage."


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
        draft = _comparison_draft(entities, calls)
        if draft and entities.upload_dimensions is not None:
            for call in calls:
                if call.tool != "compare_periods" or not call.ok or not call.result or not call.evidence_id:
                    continue
                group_by, rows, metric = (call.result[key] for key in ("group_by", "rows", "metric"))
                if group_by and rows:
                    changes = "; ".join(
                        f"{row['group']} {change_text(metric, row['change'])}"
                        for row in rows[:TOP_ROWS]
                        if row["change"] is not None
                    )
                    if changes:
                        draft.findings.append(
                            Finding(
                                claim=f"Changes by {GROUP_LABELS[group_by]}: {changes}.", evidence=[call.evidence_id]
                            )
                        )
        return draft
    return _root_cause_draft(entities, calls)
