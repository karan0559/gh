"""Dataset-specific interpretation and tool limits for imported delivery records."""

from __future__ import annotations

import calendar
import re
from collections.abc import Mapping
from typing import Any

from agent.entities import Entities, NamedPeriod
from agent.schemas import PlannedStep
from data.imports import ImportProfile

TOOLS = frozenset({"lookup_glossary", "compute_metric", "compare_periods", "explain_rate_change"})
MONTHS = {name.lower(): number for number, name in enumerate(calendar.month_name) if name}
NAMED_MONTH = re.compile(r"\b(" + "|".join(MONTHS) + r")\b", re.I)
RELATIVE_MONTH = re.compile(r"\b(?:last|latest|most recent) month\b", re.I)
DESTINATION = re.compile(r"\b(?:destinations?|regions?|cities|markets?)\b", re.I)
CATEGORY = re.compile(r"\b(?:categor(?:y|ies)|segments?|product groups?)\b", re.I)
PERFORMANCE = re.compile(r"\b(?:perform|deliver|shipment|trend|anomal|unusual|prioriti[sz]|recommend)", re.I)
INVESTIGATE = re.compile(r"\b(?:why|contribut\w*|drivers?|declin\w*|deteriorat\w*)\b", re.I)


def _month(year: int, month: int) -> NamedPeriod:
    from datetime import date

    name = calendar.month_abbr[month]
    return NamedPeriod(
        start=date(year, month, 1),
        end=date(year, month, calendar.monthrange(year, month)[1]),
        label=f"{name} {year}",
        kind="month",
    )


def enrich(entities: Entities, question: str, profile: ImportProfile) -> Entities:
    """Resolve dataset-relative dates without implying that the file is a live feed."""
    periods = list(entities.periods)
    notes = list(entities.assumptions)
    groups = entities.group_by
    if not periods:
        if RELATIVE_MONTH.search(question):
            periods = [_month(profile.last.year, profile.last.month)]
            notes.append("Last month refers to the latest month present in this import.")
        else:
            for match in NAMED_MONTH.finditer(question):
                if match[0] == "may":  # lower-case modal verb
                    continue
                month = MONTHS[match[0].lower()]
                year = profile.last.year - int(month > profile.last.month)
                periods.append(_month(year, month))
    periods = list({(period.start, period.end): period for period in periods}.values())
    if CATEGORY.search(question):
        groups = "category"
    elif DESTINATION.search(question):
        groups = "destination"
    elif re.search(r"\b(?:trend|anomal\w*|unusual|over time)\b", question, re.I) and not groups:
        groups = "month"
    if not periods and INVESTIGATE.search(question):
        periods = [_month(profile.last.year, profile.last.month)]
        notes.append("The investigation uses the latest month present in this import.")
    return entities.model_copy(
        update={
            "upload_dimensions": list(profile.dimensions),
            "states": [],
            "seller_ids": [],
            "periods": periods,
            "group_by": groups,
            "metric": entities.metric or ("late_delivery_rate" if PERFORMANCE.search(question) else None),
            "assumptions": [
                *notes,
                f"The import groups orders by {profile.cohort.replace('_', ' ')}. Only rows in the file are counted.",
            ],
        }
    )


def allowed(step: PlannedStep, profile: ImportProfile) -> bool:
    if step.tool not in TOOLS:
        return False
    if step.tool == "lookup_glossary":
        return True
    groups = (None, "month", "quarter", "lateness", *profile.dimensions)
    filters = step.args.get("filters", {})
    if not isinstance(filters, Mapping) or set(filters) - set(profile.dimensions):
        return False
    if step.args.get("metric") not in profile.metrics or step.args.get("group_by") not in groups:
        return False
    if step.tool == "explain_rate_change" and step.args.get("dimension") not in profile.dimensions:
        return False
    for name in ("period", "period_a", "period_b"):
        if name not in step.args:
            continue
        value: Any = step.args[name]
        start, end = profile.window
        if not isinstance(value, dict) or not all(isinstance(value.get(key), str) for key in ("start", "end")):
            return False
        if not start.isoformat() <= value["start"] <= value["end"] <= end.isoformat():
            return False
    return True
