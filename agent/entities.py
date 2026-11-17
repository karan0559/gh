"""The regex pre-pass: dates, IDs and named filters come from the question's own text, so a model cannot invent them.

Period arithmetic also happens here, in code, so the LLM is handed exact dates and never does date maths.
"""

from __future__ import annotations

import datetime
import re
from typing import Literal, cast

from pydantic import BaseModel, Field

from agent.schemas import Classification, Comparison, Intent
from data.config import END_DATE, START_DATE
from tools.metrics import ChannelFilter, GroupBy, MetricFilters, MetricName, Period, RegionFilter, SegmentFilter

PeriodKind = Literal["quarter", "month", "year", "range"]

_MONTHS = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)
_MONTH_WORDS = "|".join(sorted({*_MONTHS, *(name[:3] for name in _MONTHS), "sept"}, key=len, reverse=True))
_QUARTER_YEAR_FIRST = re.compile(r"\b(\d{4})[\s-]*Q([1-4])\b", re.I)
_QUARTER = re.compile(r"\bQ([1-4])(?:\s*(?:of\s+)?(?:FY\s*)?(\d{4}))?\b", re.I)
_MONTH = re.compile(rf"\b({_MONTH_WORDS})\.?\s+(?:of\s+)?(\d{{4}})\b", re.I)
_ISO_RANGE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\s*(?:to|through|until|and|-)\s*(\d{4}-\d{2}-\d{2})\b", re.I)
_YEAR = re.compile(r"\b(?:FY\s*)?(20\d{2})\b", re.I)
_LATEST_QUARTER = re.compile(r"\b(?:last|latest|most recent)\s+quarter\b", re.I)
_REGION = re.compile(r"\b(north|south|east|west)(?:ern)?\b", re.I)
_PRODUCT_ID = re.compile(r"\bP-\d{2}\b", re.I)
_CUSTOMER_ID = re.compile(r"\bCU-[RB]\d{3,4}\b", re.I)
_CAMPAIGN_ID = re.compile(r"\bC-\d{2}\b", re.I)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
_GROUP_BY = re.compile(r"\b(?:by|per|for each|across)\s+(region|category|product|channel|segment|customer)s?\b", re.I)
_CHANNEL = re.compile(r"\b(online|marketplace)\b|\b(store|direct)\s+channel\b", re.I)
_SEGMENT = re.compile(r"\b(b2b|retail)\b", re.I)
_CATEGORY = re.compile(r"\b(electronics|apparel|home|grocery|beauty|sports)\b", re.I)
_YEAR_ON_YEAR = re.compile(r"\b(?:yoy|year[\s-]on[\s-]year|year[\s-]over[\s-]year|same quarter last year)\b", re.I)
_METRICS: tuple[tuple[re.Pattern[str], MetricName], ...] = (
    (re.compile(r"\bgross\s+(?:revenue|sales)\b", re.I), "gross_revenue"),
    (re.compile(r"\bnet\s+(?:revenue|sales)\b", re.I), "net_revenue"),
    (re.compile(r"\b(?:aov|average order value)\b", re.I), "aov"),
    (re.compile(r"\breturn rates?\b", re.I), "return_rate"),
    (re.compile(r"\b(?:order count|orders?\b)", re.I), "order_count"),
)
_AMBIGUOUS_REVENUE = re.compile(r"\b(?:revenue|sales)\b", re.I)
# "email addresses" is a noun, not a request to send something.
_SHARE = re.compile(r"\b(?:e-?mail|send|share|forward|schedule|export)\b(?!\s+address)", re.I)
_ROOT_CAUSE = re.compile(r"\b(?:why|cause[sd]?|drivers?|reasons?|explain|what happened)\b", re.I)
_COMPARE = re.compile(
    r"\b(?:compare[sd]?|comparison|vs\.?|versus|against|difference|qoq|yoy|year[\s-]on[\s-]year)\b", re.I
)
_DEFINITION = re.compile(
    r"^\s*(?:what\s+is|what's|what\s+does|what\s+do\s+you\s+mean|define|meaning\s+of|how\s+(?:is|do\s+we)\s+.*"
    r"(?:defined|calculated|calculate|measure)|who\s+can|can\s+i\s|may\s+i\s|is\s+it\s+allowed|what\s+counts)",
    re.I,
)
_KPI = re.compile(r"\b(?:what\s+(?:was|were|is|are)|how\s+(?:much|many)|show|give|total|report)\b", re.I)


class NamedPeriod(Period):
    label: str
    kind: PeriodKind


class Entities(BaseModel):
    metric: MetricName | None = None
    regions: list[str] = Field(default_factory=list)
    periods: list[NamedPeriod] = Field(default_factory=list)
    product_ids: list[str] = Field(default_factory=list)
    customer_ids: list[str] = Field(default_factory=list)
    campaign_ids: list[str] = Field(default_factory=list)
    emails: list[str] = Field(default_factory=list)
    group_by: GroupBy | None = None
    channel: ChannelFilter | None = None
    segment: SegmentFilter | None = None
    category: str | None = None
    comparison: Comparison | None = None
    assumptions: list[str] = Field(default_factory=list)
    target: NamedPeriod | None = None
    baseline: NamedPeriod | None = None
    last_year_target: NamedPeriod | None = None
    last_year_baseline: NamedPeriod | None = None

    def filters(self) -> MetricFilters:
        """Filters for one-region questions. Several regions are compared by grouping, not by filtering."""
        return MetricFilters(
            # MetricFilters validates the name at runtime; the cast only informs the type checker.
            region=cast(RegionFilter, self.regions[0]) if len(self.regions) == 1 else None,
            channel=self.channel,
            segment=self.segment,
            category=self.category,
            product_id=self.product_ids[0] if len(self.product_ids) == 1 else None,
            customer_id=self.customer_ids[0] if len(self.customer_ids) == 1 else None,
        )


def _quarter_period(year: int, quarter: int) -> NamedPeriod:
    period = Period.quarter(year, quarter)
    return NamedPeriod(start=period.start, end=period.end, label=f"Q{quarter} {year}", kind="quarter")


def _month_period(year: int, month: int) -> NamedPeriod:
    start = datetime.date(year, month, 1)
    next_start = datetime.date(year + 1, 1, 1) if month == 12 else datetime.date(year, month + 1, 1)
    return NamedPeriod(
        start=start,
        end=next_start - datetime.timedelta(days=1),
        label=f"{start.strftime('%b')} {year}",
        kind="month",
    )


def _year_period(year: int) -> NamedPeriod:
    return NamedPeriod(start=datetime.date(year, 1, 1), end=datetime.date(year, 12, 31), label=f"FY{year}", kind="year")


def _range_period(start: datetime.date, end: datetime.date) -> NamedPeriod:
    return NamedPeriod(start=start, end=end, label=f"{start.isoformat()} to {end.isoformat()}", kind="range")


def _within_data(period: Period) -> bool:
    return START_DATE <= period.start and period.end <= END_DATE


def _latest_quarter(quarter: int) -> NamedPeriod:
    """The most recent complete occurrence of a quarter in the data."""
    for year in range(END_DATE.year, START_DATE.year - 1, -1):
        candidate = _quarter_period(year, quarter)
        if _within_data(candidate):
            return candidate
    return _quarter_period(END_DATE.year, quarter)


def _latest_full_quarter() -> NamedPeriod:
    return _quarter_period(END_DATE.year, (END_DATE.month - 1) // 3 + 1)


def _extract_periods(question: str) -> tuple[list[NamedPeriod], list[str]]:
    """Find periods in reading order. Matched text is blanked so a quarter's year is not also read as a year."""
    found: list[tuple[int, NamedPeriod | int]] = []
    assumptions: list[str] = []
    text = question

    def blank(match: re.Match[str]) -> str:
        return " " * len(match.group(0))

    for match in _ISO_RANGE.finditer(text):
        try:
            start, end = datetime.date.fromisoformat(match[1]), datetime.date.fromisoformat(match[2])
        except ValueError:
            continue
        if start <= end:
            found.append((match.start(), _range_period(start, end)))
    text = _ISO_RANGE.sub(blank, text)
    for match in _QUARTER_YEAR_FIRST.finditer(text):
        found.append((match.start(), _quarter_period(int(match[1]), int(match[2]))))
    text = _QUARTER_YEAR_FIRST.sub(blank, text)
    for match in _MONTH.finditer(text):
        month = next(i for i, name in enumerate(_MONTHS, 1) if name.startswith(match[1].lower()[:3]))
        found.append((match.start(), _month_period(int(match[2]), month)))
    text = _MONTH.sub(blank, text)
    for match in _QUARTER.finditer(text):
        found.append((match.start(), _quarter_period(int(match[2]), int(match[1])) if match[2] else int(match[1])))
    text = _QUARTER.sub(blank, text)
    for match in _YEAR.finditer(text):
        found.append((match.start(), _year_period(int(match[1]))))
    for match in _LATEST_QUARTER.finditer(text):
        latest = _latest_full_quarter()
        found.append((match.start(), latest))
        assumptions.append(f"Read '{match[0]}' as {latest.label}, the latest full quarter in the data.")
    found.sort(key=lambda item: item[0])
    return _fill_missing_years([item for _, item in found], assumptions), assumptions


def _fill_missing_years(items: list[NamedPeriod | int], assumptions: list[str]) -> list[NamedPeriod]:
    """A bare 'Q3' takes the year named elsewhere in the question, or else its latest occurrence in the data."""
    named_years = [item.start.year for item in items if isinstance(item, NamedPeriod)]
    periods: list[NamedPeriod] = []
    for item in items:
        if isinstance(item, NamedPeriod):
            periods.append(item)
        elif named_years:
            periods.append(_quarter_period(named_years[0], item))
        else:
            latest = _latest_quarter(item)
            periods.append(latest)
            assumptions.append(f"No year was given for Q{item}, so this uses {latest.label}, the latest in the data.")
    return periods


def _same_day_last_year(day: datetime.date) -> datetime.date:
    try:
        return day.replace(year=day.year - 1)
    except ValueError:
        return day.replace(year=day.year - 1, day=28)


def last_year(period: NamedPeriod) -> NamedPeriod:
    start, end = _same_day_last_year(period.start), _same_day_last_year(period.end)
    if period.kind == "quarter":
        return _quarter_period(start.year, (start.month - 1) // 3 + 1)
    if period.kind == "month":
        return _month_period(start.year, start.month)
    if period.kind == "year":
        return _year_period(start.year)
    return _range_period(start, end)


def previous_period(period: NamedPeriod) -> NamedPeriod:
    """The period straight before this one, of the same kind."""
    if period.kind == "quarter":
        quarter = (period.start.month - 1) // 3 + 1
        return (
            _quarter_period(period.start.year - 1, 4)
            if quarter == 1
            else _quarter_period(period.start.year, quarter - 1)
        )
    if period.kind == "month":
        before = period.start - datetime.timedelta(days=1)
        return _month_period(before.year, before.month)
    if period.kind == "year":
        return _year_period(period.start.year - 1)
    length = period.end - period.start
    end = period.start - datetime.timedelta(days=1)
    return _range_period(end - length, end)


def _usable(period: NamedPeriod | None) -> NamedPeriod | None:
    return period if period is not None and _within_data(period) else None


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))


def _detect_metric(question: str) -> tuple[MetricName | None, list[str]]:
    for pattern, metric in _METRICS[:4]:
        if pattern.search(question):
            return metric, []
    if _AMBIGUOUS_REVENUE.search(question):
        return "net_revenue", ["'Revenue' was read as net revenue, the official definition."]
    if _METRICS[4][0].search(question):
        return "order_count", []
    return None, []


def _channel(question: str) -> ChannelFilter | None:
    match = _CHANNEL.search(question)
    return (match[1] or match[2]).lower() if match else None  # type: ignore[return-value]


def extract_entities(question: str) -> Entities:
    """Read everything the question states explicitly. Nothing here calls a model."""
    periods, period_notes = _extract_periods(question)
    metric, metric_notes = _detect_metric(question)
    group = _GROUP_BY.search(question)
    segment = _SEGMENT.search(question)
    category = _CATEGORY.search(question)
    return Entities(
        metric=metric,
        regions=_unique([match.capitalize() for match in _REGION.findall(question)]),
        periods=periods,
        product_ids=_unique([value.upper() for value in _PRODUCT_ID.findall(question)]),
        customer_ids=_unique([value.upper() for value in _CUSTOMER_ID.findall(question)]),
        campaign_ids=_unique([value.upper() for value in _CAMPAIGN_ID.findall(question)]),
        emails=_unique(_EMAIL.findall(question)),
        group_by=group[1].lower() if group else None,  # type: ignore[arg-type]
        channel=_channel(question),
        segment=segment[1].lower() if segment else None,  # type: ignore[arg-type]
        category=category[1].capitalize() if category else None,
        comparison="year_on_year" if _YEAR_ON_YEAR.search(question) else None,
        assumptions=[*period_notes, *metric_notes],
    )


def classify_by_rules(question: str, entities: Entities) -> Classification:
    """Used when no LLM is available. Order matters: a share request can also mention a metric or a period."""
    intent: Intent = "unknown"
    if _SHARE.search(question):
        intent = "report_share"
    elif _DEFINITION.search(question) and not entities.periods:
        intent = "definition"
    elif _ROOT_CAUSE.search(question):
        intent = "root_cause"
    elif _COMPARE.search(question) or len(entities.periods) > 1 or (len(entities.regions) > 1 and entities.periods):
        intent = "comparison"
    elif _KPI.search(question) or (entities.metric and entities.periods):
        intent = "kpi_lookup"
    return Classification(
        intent=intent,
        confidence=0.3 if intent == "unknown" else 0.8,
        metric=entities.metric,
        group_by=entities.group_by,
        comparison=entities.comparison,
    )


def merge_classification(entities: Entities, classification: Classification) -> Entities:
    """Fill gaps from the classifier. The regex values win, and dates and IDs can only ever come from the regex."""
    return entities.model_copy(
        update={
            "metric": entities.metric or classification.metric,
            "regions": entities.regions or ([classification.region] if classification.region else []),
            "group_by": entities.group_by or classification.group_by,
            "comparison": entities.comparison or classification.comparison,
        }
    )


def resolve_periods(entities: Entities) -> Entities:
    """Work out the exact dates for the question. Baselines outside the data are left empty, not invented."""
    if not entities.periods:
        return entities
    if len(entities.periods) > 1:
        ordered = sorted(entities.periods, key=lambda period: period.start)
        baseline, target = ordered[0], ordered[-1]
    else:
        target = entities.periods[0]
        baseline = last_year(target) if entities.comparison == "year_on_year" else previous_period(target)
    target_last_year = last_year(target)
    baseline_last_year = last_year(baseline)
    return entities.model_copy(
        update={
            "target": target,
            "baseline": _usable(baseline),
            "last_year_target": _usable(target_last_year) if target_last_year != baseline else None,
            "last_year_baseline": _usable(baseline_last_year) if target_last_year != baseline else None,
        }
    )


def outside_data(entities: Entities) -> list[str]:
    """Labels of asked-for periods with no complete coverage in the data."""
    return [period.label for period in entities.periods if not _within_data(period)]


_SHARE_PHRASE = re.compile(
    r"\b(?:and\s+)?(?:please\s+)?(?:e-?mail|send|share|forward)\b"
    r"(?:\s+(?:it|this|that|them|me|the\s+(?:report|analysis|answer|results?|findings)))?(?:\s+to)?",
    re.I,
)


def share_subject(question: str) -> str:
    """What the email is about, without the recipient: an approver may change who it goes to."""
    topic = _SHARE_PHRASE.sub(" ", _EMAIL.sub(" ", question))
    topic = re.sub(r"\s+", " ", topic).strip(" ,.?!")
    topic = re.sub(r"\s+(?:to|with)$", "", topic, flags=re.I)
    topic = re.sub(r"^(?:the|a|an)\s+", "", topic, flags=re.I)
    return (topic[:1].upper() + topic[1:]) if topic else "Analysis"


_CHANGE_WORD = re.compile(r"\b(?:drop|fall|fell|dip|decline|decrease)", re.I)


def is_share_request(question: str) -> bool:
    return bool(_SHARE.search(question))


def share_analysis_intent(question: str, entities: Entities) -> Intent:
    """For 'email the Q3 North revenue drop analysis to x', the analysis to run before proposing the email."""
    stripped = _SHARE_PHRASE.sub(" ", _EMAIL.sub(" ", question))
    # Checked first: "the revenue drop analysis" names a metric and a period too, and the general rules would
    # then pick a KPI lookup, so the email would carry one figure instead of the causes.
    if _ROOT_CAUSE.search(stripped) or _CHANGE_WORD.search(stripped):
        return "root_cause"
    intent = classify_by_rules(stripped, entities).intent
    return "kpi_lookup" if intent in ("unknown", "report_share", "definition") else intent


def missing_entity_question(intent: Intent, entities: Entities) -> str | None:
    """A clarifying question when a required entity is absent, or None when the question can be answered."""
    needs_period = "Which period do you mean? For example, 'Q3 2026'."
    if intent == "kpi_lookup":
        if entities.metric is None:
            return (
                "Which metric do you mean: gross revenue, net revenue, order count, average order value or return rate?"
            )
        return None if entities.periods else needs_period
    if intent in ("root_cause", "comparison") and not entities.periods:
        return needs_period
    return None
