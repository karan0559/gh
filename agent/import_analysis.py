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
NAMED_MONTH = re.compile(r"\b(" + "|".join(MONTHS) + r")\b(?!\.?\s+(?:of\s+)?\d{4}\b)", re.I)
RELATIVE_MONTH = re.compile(r"\b(?:last|latest|most recent) month\b", re.I)
DESTINATION = re.compile(r"\b(?:destinations?|regions?|cities|markets?)\b", re.I)
CATEGORY = re.compile(r"\b(?:categor(?:y|ies)|segments?|product groups?)\b", re.I)
SHORT_BREAKDOWN = re.compile(
    rf"\s*(?:(?:and|now)\s+)?by\s+(?:{DESTINATION.pattern}|{CATEGORY.pattern})\s*[?!.]?\s*", re.I
)
PERFORMANCE = re.compile(r"\b(?:perform|deliver|shipment|trend|anomal|unusual|prioriti[sz]|recommend)", re.I)
INVESTIGATE = re.compile(r"\b(?:why|contribut\w*|drivers?|declin\w*|deteriorat\w*)\b", re.I)
# Include date phrases and comparisons without reading the modal verb as a month.
MAY_AS_MONTH = re.compile(
    r"\b(?:in|of|during|for|from|to|with|since|until|through|compare|between|versus|vs\.?|than|before|after)\s+may\b"
    r"|\b(?:" + "|".join(MONTHS) + r"|last month)(?:\s+\d{4})?\s+and\s+may\b|\bmay\s+\d{1,4}\b",
    re.I,
)
# Columns that exist only in imported CSV datasets, never in the Olist or dispatch tables.
IMPORT_ONLY_FIELDS = frozenset({"destination", "category"})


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
    if all(period.kind == "month" for period in periods):
        named_year = periods[0].start.year if periods else None
        date_text = question
        for address in entities.emails:
            date_text = date_text.replace(address, " " * len(address))
        if RELATIVE_MONTH.search(date_text):
            periods.append(_month(profile.last.year, profile.last.month))
            notes.append("Last month refers to the latest month present in this import.")
        may_spans = [match.span() for match in MAY_AS_MONTH.finditer(date_text)]
        for match in NAMED_MONTH.finditer(date_text):
            if match[0].lower() == "may" and not any(a <= match.start() < b for a, b in may_spans):
                continue  # the modal verb, as in "May I see..." or "it may be"
            month = MONTHS[match[0].lower()]
            if any(period.start.month == month for period in entities.periods):
                continue  # already resolved from the question, with the year rules in agent.entities
            year = named_year if named_year is not None else profile.last.year - int(month > profile.last.month)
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


def uses_import_fields(step: PlannedStep) -> bool:
    """True when a step groups, splits or filters by a field that only imported datasets have."""
    filters = step.args.get("filters")
    if isinstance(filters, Mapping) and not IMPORT_ONLY_FIELDS.isdisjoint(filters):
        return True
    return any(
        isinstance(value, str) and value in IMPORT_ONLY_FIELDS
        for value in (step.args.get("group_by"), step.args.get("dimension"))
    )
