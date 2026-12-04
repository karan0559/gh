"""The regex pre-pass: dates, IDs and named filters come from the question's own text, so a model cannot invent them.

Period arithmetic also happens here, in code, so the LLM is handed exact dates and never does date maths.
"""

from __future__ import annotations

import datetime
import re
import unicodedata
from typing import Literal, NamedTuple, cast

from pydantic import BaseModel, Field

from agent.schemas import Classification, Comparison, Intent
from tools.dataset import HISTORICAL_WINDOW, STATE_NAMES, DataWindow, State
from tools.metrics import GroupBy, MetricFilters, MetricName, Period

PeriodKind = Literal["quarter", "month", "year", "half", "range", "window"]
SELLER_MIN_DELIVERED = 30  # the glossary's rule for comparing sellers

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
_HALF = re.compile(r"\b(?:(first|second)\s+half\s+(?:of\s+)?(\d{4})|H([12])\s*(\d{4}))\b", re.I)
_MONTH = re.compile(rf"\b({_MONTH_WORDS})\.?\s+(?:(?:of|in)\s+)?(\d{{4}})\b", re.I)
_YEAR_SCOPE = re.compile(
    r"\b(?:in|during|for)\s+(?:the\s+year\s+)?(20\d{2})\b"
    r"(?!\s*,?\s*(?:and|or|against|versus|vs|compared)\b)",
    re.I,
)
_CLAUSE_END = re.compile(r"[;.!?]")
# A month named without a year ("in october"). Full names only, so "mar" or "jun" in prose is not read as a month, and
# "may" only after a date word or another month, so "may I see" or "it may be" stays a verb.
_BARE_MONTH = re.compile(rf"\b({'|'.join(name for name in _MONTHS if name != 'may')}|sept)\b", re.I)
_BARE_MAY = re.compile(
    r"(?:\b(?:in|of|during|for|from|to|with|since|until|through|compare|between|versus|vs\.?|than|before|after)"
    rf"|\b(?:{'|'.join(_MONTHS)})(?:\s+\d{{4}})?\s+and)\s+(may)\b(?![\w.+-]*@)",
    re.I,
)
_ISO_RANGE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\s*(?:to|through|until|and|-)\s*(\d{4}-\d{2}-\d{2})\b", re.I)
_YEAR = re.compile(r"\b(?:FY\s*)?(20\d{2})\b", re.I)
_LATEST_QUARTER = re.compile(r"\b(?:last|latest|most recent)\s+quarter\b", re.I)
_STATE_CODE = re.compile(rf"\b({'|'.join(STATE_NAMES)})\b")  # upper case only: "to" or "pa" in prose is not a state
_SELLER_ID = re.compile(r"\b[0-9a-f]{32}\b", re.I)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
_MIN_ORDERS = re.compile(r"\b(?:at\s+least|minimum\s+of|min\.?|>=)\s*(\d{1,5})\s+(?:delivered\s+)?orders\b", re.I)
_GROUPS: tuple[tuple[re.Pattern[str], GroupBy], ...] = (
    (re.compile(r"\bseller\s+states?\b", re.I), "seller_state"),
    (
        re.compile(r"\b(?:which|what|by|per|each|every|across|top|worst|best|most)\s+(?:\w+\s+)?sellers?\b", re.I),
        "seller",
    ),
    (
        re.compile(r"\b(?:which|what|by|per|each|every|across|top|worst|best)\s+(?:customer\s+)?states?\b", re.I),
        "customer_state",
    ),
    (re.compile(r"\b(?:by|per|each|every)\s+month\b|\bmonthly\b|\bmonth\s+by\s+month\b", re.I), "month"),
    (re.compile(r"\b(?:by|per|each|every)\s+quarter\b|\bquarterly\b", re.I), "quarter"),
    (
        re.compile(
            r"\b(?:when|if)\s+(?:an?\s+)?orders?\s+(?:arrives?|is|are|was|were)\s+late\b|\blate\s+(?:and|vs\.?|versus)"
            r"\s+on[\s-]time\b|\bon[\s-]time\s+(?:and|vs\.?|versus)\s+late\b",
            re.I,
        ),
        "lateness",
    ),
)
_YEAR_ON_YEAR = re.compile(r"\b(?:yoy|year[\s-]on[\s-]year|year[\s-]over[\s-]year|same\s+\w+\s+last\s+year)\b", re.I)
_REVIEW = re.compile(r"\breview|\bratings?\b|\bstars?\b|\bsatisf", re.I)
_METRICS: tuple[tuple[re.Pattern[str], MetricName], ...] = (
    # Only when named as a measure: "is it their hand-over or the transit?" asks about lateness, by stage.
    (
        re.compile(r"\blate\s+hand[\s-]?overs?\b|\bhand[\s-]?overs?\s+(?:rate|late|delays?)\b|\blate\s+dispatch", re.I),
        "late_hand_over_rate",
    ),
    (re.compile(r"\bdays\s+late\b|\bhow\s+late\b", re.I), "avg_days_late"),
    (re.compile(r"\bon[\s-]time\b", re.I), "on_time_rate"),
    (
        re.compile(
            r"\b(?:low|bad|negative|poor)(?:[\s-]review)?\s+(?:reviews?|ratings?|scores?|rate)\b"
            r"|\b(?:one|two|1|2)(?:\s*(?:-|or|to)\s*(?:two|2))?[\s-]stars?\b",
            re.I,
        ),
        "low_review_rate",
    ),
    (_REVIEW, "avg_review_score"),
    (re.compile(r"\blate\b|\bdelay|\blateness\b", re.I), "late_delivery_rate"),
    (re.compile(r"\bdelivery\s+(?:time|days)\b|\bdays\s+to\s+deliver\b|\bhow\s+long\b", re.I), "avg_delivery_days"),
    (re.compile(r"\bcancel", re.I), "cancellation_rate"),
    (re.compile(r"\bfreight\b|\bshipping\s+costs?\b", re.I), "freight_share"),
    (re.compile(r"\bgmv\b|\bgross\s+merchandise\b", re.I), "gmv"),
    (re.compile(r"\bdelivered\s+orders\b", re.I), "delivered_orders"),
)
_AMBIGUOUS_REVENUE = re.compile(r"\b(?:revenue|sales)\b", re.I)
# "How many sales" asks for a count, not a value. Found on the live dispatch data on 4 Dec, where it was refused as GMV.
_SALES_COUNT = re.compile(r"\b(?:how\s+many|(?:total\s+)?number\s+of|count\s+of)\s+(?:\w+\s+)?sales\b", re.I)
_ORDERS = re.compile(r"\b(?:order\s+count|number\s+of\s+orders|how\s+many\s+orders|orders)\b", re.I)
_STAGE = re.compile(r"\bhand[\s-]?overs?\b|\btransit\b|\bcarrier\b|\bstage\b|\bwhere\b.*\btime\b|\bdispatch", re.I)
# "email addresses" is a noun, not a request to send something.
# "share" is also a noun: "freight share" and "share of orders" ask for a figure, not to send something. Found by
# the first real-data evaluation run on 21 Nov (kpi-07).
_SHARE = re.compile(
    r"\b(?:e-?mail|send|forward|schedule|export)\b(?!\s+address)"
    r"|\bsubmit(?:\s+(?:it|the report))?\s+for\s+approval\b"
    r"|(?<!freight\s)(?<!market\s)(?<!the\s)(?<!a\s)\bshare\b(?!\s+of\b)",
    re.I,
)
_ROOT_CAUSE = re.compile(r"\b(?:why|cause[sd]?|drivers?|drove|reasons?|explain|what\s+happened)\b", re.I)
_COMPARE = re.compile(
    r"\b(?:compare[sd]?|comparison|vs\.?|versus|against|difference|qoq|yoy|year[\s-]on[\s-]year)\b", re.I
)
_DEFINITION = re.compile(
    r"^\s*(?:what\s+is|what's|what\s+does|what\s+do\s+you\s+mean|define|meaning\s+of|how\s+(?:is|do\s+we)\s+.*"
    r"(?:defined|calculated|calculate|measure)|who\s+can|can\s+i\s|may\s+i\s|is\s+it\s+allowed|what\s+counts"
    r"|where\s+does\s+the\s+data)",
    re.I,
)
_KPI = re.compile(
    r"\b(?:what\s+(?:was|were|is|are)|how\s+(?:much|many|lower|higher)|show|give|total|report|which|list)\b", re.I
)


def _plain(text: str) -> str:
    """Lower case without accents, so 'São Paulo' and 'Sao Paulo' read the same."""
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).lower()


# Full state names, longest first so "Mato Grosso do Sul" wins over "Mato Grosso". Pará is left out: "para" is a
# common word, so that state is recognised by its code only.
_STATE_NAMES = sorted(
    [(_plain(name), code) for code, name in STATE_NAMES.items() if code != "PA"]
    + [("pune", "MH"), ("hyderabad", "TG"), ("bengaluru", "KA"), ("bangalore", "KA")],
    key=lambda pair: -len(pair[0]),
)


class _BareMonth(NamedTuple):
    """A month named without a year, resolved once the whole question has been read."""

    month: int


class NamedPeriod(Period):
    label: str
    kind: PeriodKind


class Entities(BaseModel):
    metric: MetricName | None = None
    states: list[str] = Field(default_factory=list)
    periods: list[NamedPeriod] = Field(default_factory=list)
    seller_ids: list[str] = Field(default_factory=list)
    emails: list[str] = Field(default_factory=list)
    group_by: GroupBy | None = None
    upload_dimensions: list[Literal["destination", "category"]] | None = None
    comparison: Comparison | None = None
    stage: bool = Field(default=False, description="The question asks where time was lost: hand-over or transit.")
    min_delivered: int | None = None
    assumptions: list[str] = Field(default_factory=list)
    target: NamedPeriod | None = None
    baseline: NamedPeriod | None = None
    last_year_target: NamedPeriod | None = None
    last_year_baseline: NamedPeriod | None = None

    def filters(self) -> MetricFilters:
        """Filters for one-state or one-seller questions. Several states are compared by grouping, not filtering."""
        return MetricFilters(
            # MetricFilters validates the code at runtime; the cast only informs the type checker.
            customer_state=cast(State, self.states[0]) if len(self.states) == 1 else None,
            seller_id=self.seller_ids[0] if len(self.seller_ids) == 1 else None,
        )


def _quarter_period(year: int, quarter: int) -> NamedPeriod:
    period = Period.quarter(year, quarter)
    return NamedPeriod(start=period.start, end=period.end, label=f"Q{quarter} {year}", kind="quarter")


def _half_period(year: int, half: int) -> NamedPeriod:
    start = datetime.date(year, 1 if half == 1 else 7, 1)
    end = datetime.date(year, 6, 30) if half == 1 else datetime.date(year, 12, 31)
    return NamedPeriod(start=start, end=end, label=f"H{half} {year}", kind="half")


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
    return NamedPeriod(start=datetime.date(year, 1, 1), end=datetime.date(year, 12, 31), label=str(year), kind="year")


def _range_period(start: datetime.date, end: datetime.date) -> NamedPeriod:
    return NamedPeriod(start=start, end=end, label=f"{start.isoformat()} to {end.isoformat()}", kind="range")


def window_period(window: DataWindow = HISTORICAL_WINDOW) -> NamedPeriod:
    """The whole analysis window, used when a question names no period."""
    return NamedPeriod(start=window[0], end=window[1], label=f"{window[0]} to {window[1]}", kind="window")


def _within_data(period: Period, window: DataWindow) -> bool:
    return window[0] <= period.start and period.end <= window[1]


def _latest_quarter(quarter: int, window: DataWindow) -> NamedPeriod:
    """The most recent complete occurrence of a quarter in the data."""
    for year in range(window[1].year, window[0].year - 1, -1):
        candidate = _quarter_period(year, quarter)
        if _within_data(candidate, window):
            return candidate
    return _quarter_period(window[1].year, quarter)


def _latest_full_quarter(window: DataWindow) -> NamedPeriod:
    """The last complete quarter, or the available window if there is no full quarter."""
    year, quarter = window[1].year, (window[1].month - 1) // 3 + 1
    candidate = _quarter_period(year, quarter)
    while candidate.start >= window[0]:
        if _within_data(candidate, window):
            return candidate
        year, quarter = (year - 1, 4) if quarter == 1 else (year, quarter - 1)
        candidate = _quarter_period(year, quarter)
    return window_period(window)


def _extract_periods(question: str, window: DataWindow) -> tuple[list[NamedPeriod], list[str]]:
    """Find periods in reading order. Matched text is blanked so a quarter's year is not also read as a year."""
    found: list[tuple[int, NamedPeriod | int | _BareMonth]] = []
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
    for match in _HALF.finditer(text):
        half = 1 if (match[1] or "").lower() == "first" or match[3] == "1" else 2
        found.append((match.start(), _half_period(int(match[2] or match[4]), half)))
    text = _HALF.sub(blank, text)
    for match in _QUARTER_YEAR_FIRST.finditer(text):
        found.append((match.start(), _quarter_period(int(match[1]), int(match[2]))))
    text = _QUARTER_YEAR_FIRST.sub(blank, text)
    for match in _MONTH.finditer(text):
        month = next(i for i, name in enumerate(_MONTHS, 1) if name.startswith(match[1].lower()[:3]))
        found.append((match.start(), _month_period(int(match[2]), month)))
    text = _MONTH.sub(blank, text)
    for match in _BARE_MONTH.finditer(text):
        month = next(i for i, full in enumerate(_MONTHS, 1) if full.startswith(match[1].lower()[:3]))
        found.append((match.start(1), _BareMonth(month)))
    found.extend((match.start(1), _BareMonth(5)) for match in _BARE_MAY.finditer(text))
    text = _BARE_MAY.sub(blank, _BARE_MONTH.sub(blank, text))
    for match in _QUARTER.finditer(text):
        found.append((match.start(), _quarter_period(int(match[2]), int(match[1])) if match[2] else int(match[1])))
    text = _QUARTER.sub(blank, text)
    # A year introducing a clause supplies its months' year. Keep independent years as full periods.
    scope_limit = len(text)
    for scope in reversed(list(_YEAR_SCOPE.finditer(text))):
        punctuation = _CLAUSE_END.search(text, scope.end(), scope_limit)
        scope_end = punctuation.start() if punctuation else scope_limit
        scope_limit = scope.start()
        year = int(scope[1])
        used = False
        for index, (pos, item) in enumerate(found):
            if scope.end() <= pos < scope_end:
                if isinstance(item, _BareMonth):
                    found[index] = (pos, _month_period(year, item.month))
                    used = True
                elif isinstance(item, NamedPeriod) and item.kind == "month" and item.start.year == year:
                    used = True
        if used:
            text = text[: scope.start(1)] + " " * len(scope[1]) + text[scope.end(1) :]
    for match in _YEAR.finditer(text):
        found.append((match.start(), _year_period(int(match[1]))))
    for match in _LATEST_QUARTER.finditer(text):
        latest = _latest_full_quarter(window)
        found.append((match.start(), latest))
        detail = "the full available window" if latest.kind == "window" else "the latest full quarter in the data"
        assumptions.append(f"Read '{match[0]}' as {latest.label}, {detail}.")
    found.sort(key=lambda item: item[0])
    return _fill_missing_years([item for _, item in found], assumptions, window), assumptions


def _latest_month(month: int, window: DataWindow) -> NamedPeriod:
    """The most recent occurrence of a month that overlaps the data, so a partial final month still counts."""
    for year in range(window[1].year, window[0].year - 1, -1):
        candidate = _month_period(year, month)
        if candidate.start <= window[1] and window[0] <= candidate.end:
            return candidate
    return _month_period(window[1].year, month)


def _fill_missing_years(
    items: list[NamedPeriod | int | _BareMonth], assumptions: list[str], window: DataWindow
) -> list[NamedPeriod]:
    """A bare 'Q3' or 'October' takes the year named elsewhere in the question, or else its latest occurrence."""
    named_years = [item.start.year for item in items if isinstance(item, NamedPeriod)]
    periods: list[NamedPeriod] = []
    for item in items:
        if isinstance(item, NamedPeriod):
            periods.append(item)
        elif isinstance(item, _BareMonth):
            if named_years:
                periods.append(_month_period(named_years[0], item.month))
            else:
                latest = _latest_month(item.month, window)
                periods.append(latest)
                assumptions.append(f"No year was given for {latest.label[:3]}, so this uses {latest.label}.")
        elif named_years:
            periods.append(_quarter_period(named_years[0], item))
        else:
            latest = _latest_quarter(item, window)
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
    if period.kind == "half":
        return _half_period(start.year, 1 if start.month == 1 else 2)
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
    if period.kind == "half":
        return _half_period(period.start.year - 1, 2) if period.start.month == 1 else _half_period(period.start.year, 1)
    length = period.end - period.start
    end = period.start - datetime.timedelta(days=1)
    return _range_period(end - length, end)


def _usable(period: NamedPeriod | None, window: DataWindow) -> NamedPeriod | None:
    return period if period is not None and _within_data(period, window) else None


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))


def _detect_metric(question: str) -> tuple[MetricName | None, list[str]]:
    for pattern, metric in _METRICS:
        if pattern.search(question):
            return metric, []
    if _SALES_COUNT.search(question):
        return "order_count", ["'How many sales' was read as the number of orders."]
    if _AMBIGUOUS_REVENUE.search(question):
        return "gmv", ["'Revenue' or 'sales' was read as GMV: item value of delivered orders, without freight."]
    if _ORDERS.search(question):
        return "order_count", []
    return None, []


def _states(question: str) -> list[str]:
    found = [(match.start(), match[1]) for match in _STATE_CODE.finditer(question)]
    plain = _plain(question)
    for name, code in _STATE_NAMES:
        for match in re.finditer(rf"\b{re.escape(name)}\b", plain):
            found.append((match.start(), code))
        plain = re.sub(rf"\b{re.escape(name)}\b", lambda m: " " * len(m[0]), plain)
    return _unique([code for _, code in sorted(found)])


def _group_by(question: str) -> GroupBy | None:
    for pattern, group in _GROUPS:
        if pattern.search(question):
            return group
    return None


def without_email_addresses(question: str) -> str:
    return _EMAIL.sub(" ", question)


def extract_entities(question: str, window: DataWindow = HISTORICAL_WINDOW) -> Entities:
    """Read everything the question states explicitly. Nothing here calls a model."""
    emails = _unique(_EMAIL.findall(question))
    question = without_email_addresses(question)
    periods, period_notes = _extract_periods(question, window)
    metric, metric_notes = _detect_metric(question)
    group_by = _group_by(question)
    if group_by == "lateness" and metric in ("late_delivery_rate", "on_time_rate", "avg_days_late"):
        group_by = None  # "how late are late orders" is not a split by lateness
    minimum = _MIN_ORDERS.search(question)
    return Entities(
        metric=metric,
        states=_states(question),
        periods=periods,
        seller_ids=_unique([value.lower() for value in _SELLER_ID.findall(question)]),
        emails=emails,
        group_by=group_by,
        comparison="year_on_year" if _YEAR_ON_YEAR.search(question) else None,
        stage=bool(_STAGE.search(question)),
        min_delivered=int(minimum[1]) if minimum else None,
        assumptions=[*period_notes, *metric_notes],
    )


def classify_by_rules(question: str, entities: Entities) -> Classification:
    """Used when no LLM is available. Order matters: a share request can also mention a metric or a period."""
    intent: Intent = "unknown"
    if _SHARE.search(question):
        intent = "report_share"
    elif _DEFINITION.search(question) and not entities.periods and not entities.states:
        intent = "definition"
    elif _ROOT_CAUSE.search(question):
        intent = "root_cause"
    elif _COMPARE.search(question) or len(entities.periods) > 1 or (len(entities.states) > 1 and entities.periods):
        intent = "comparison"
    elif _KPI.search(question) or (entities.metric and (entities.periods or entities.group_by)):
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
            "states": entities.states
            or ([classification.state] if classification.state and entities.upload_dimensions is None else []),
            "group_by": entities.group_by or classification.group_by,
            "comparison": entities.comparison or classification.comparison,
        }
    )


def _default_window(entities: Entities, intent: str, data_window: DataWindow) -> Entities:
    """No period named: a lookup, a state comparison or a seller question covers the whole analysis window."""
    if entities.periods:
        return entities
    state_gap = intent == "root_cause" and len(entities.states) > 1
    if intent != "kpi_lookup" and not state_gap:
        return entities
    window = window_period(data_window)
    note = f"No period was named, so this covers the whole analysis window, {window.label}."
    return entities.model_copy(update={"periods": [window], "assumptions": [*entities.assumptions, note]})


def _seller_minimum(entities: Entities) -> Entities:
    if entities.group_by != "seller" or entities.min_delivered is not None:
        return entities
    note = f"Sellers are compared only with at least {SELLER_MIN_DELIVERED} delivered orders, per the glossary."
    return entities.model_copy(
        update={"min_delivered": SELLER_MIN_DELIVERED, "assumptions": [*entities.assumptions, note]}
    )


def resolve_periods(entities: Entities, intent: str = "kpi_lookup", window: DataWindow = HISTORICAL_WINDOW) -> Entities:
    """Work out the exact dates for the question. Baselines outside the data are left empty, not invented."""
    entities = _seller_minimum(_default_window(entities, intent, window))
    if not entities.periods:
        return entities
    if len(entities.periods) > 1:
        ordered = sorted(entities.periods, key=lambda period: period.start)
        baseline, target = ordered[0], ordered[-1]
    else:
        target = entities.periods[0]
        if target.kind == "window":
            return entities.model_copy(update={"target": target})
        baseline = last_year(target) if entities.comparison == "year_on_year" else previous_period(target)
    target_last_year = last_year(target)
    baseline_last_year = last_year(baseline)
    return entities.model_copy(
        update={
            "target": target,
            "baseline": _usable(baseline, window),
            "last_year_target": _usable(target_last_year, window) if target_last_year != baseline else None,
            "last_year_baseline": _usable(baseline_last_year, window) if target_last_year != baseline else None,
        }
    )


def outside_data(entities: Entities, window: DataWindow = HISTORICAL_WINDOW) -> list[str]:
    """Labels of asked-for periods with no complete coverage in the analysis window."""
    return [period.label for period in entities.periods if not _within_data(period, window)]


def is_state_gap(intent: str, entities: Entities) -> bool:
    """'Why are deliveries to RJ late more often than to MG?': two or more states, one period, no change over time."""
    return intent == "root_cause" and len(entities.states) > 1 and entities.baseline is None


_SHARE_PHRASE = re.compile(
    r"\b(?:and\s+)?(?:please\s+)?(?:e-?mail|send|share|forward)\b"
    r"(?:\s+(?:it|this|that|them|me|the\s+(?:report|analysis|answer|results?|findings|summary)))?(?:\s+to)?",
    re.I,
)


def share_subject(question: str) -> str:
    """What the email is about, without the recipient: an approver may change who it goes to."""
    topic = _SHARE_PHRASE.sub(" ", _EMAIL.sub(" ", question))
    topic = re.sub(r"\s+", " ", topic).strip(" ,.?!")
    topic = re.sub(r"\s+(?:to|with)$", "", topic, flags=re.I)
    topic = re.sub(r"^(?:the|a|an)\s+", "", topic, flags=re.I)
    return (topic[:1].upper() + topic[1:]) if topic else "Analysis"


_CHANGE_WORD = re.compile(r"\b(?:drop|fall|fell|dip|decline|decrease|rise|rose|increase|spike|jump|went\s+up)", re.I)


def is_share_request(question: str) -> bool:
    return bool(_SHARE.search(question))


def share_analysis_intent(question: str, entities: Entities) -> Intent:
    """For 'email the March 2018 late-delivery summary to x', the analysis to run before proposing the email."""
    stripped = _SHARE_PHRASE.sub(" ", _EMAIL.sub(" ", question))
    # Checked first: "the late-delivery spike analysis" names a metric and a period too, and the general rules
    # would then pick a KPI lookup, so the email would carry one figure instead of the analysis.
    if _ROOT_CAUSE.search(stripped) or _CHANGE_WORD.search(stripped):
        return "root_cause"
    intent = classify_by_rules(stripped, entities).intent
    return "kpi_lookup" if intent in ("unknown", "report_share", "definition") else intent


def missing_entity_question(intent: Intent, entities: Entities) -> str | None:
    """A clarifying question when a required entity is absent, or None when the question can be answered."""
    needs_period = "Which period do you mean? For example, 'Q1 2018' or 'March 2018'."
    if intent == "kpi_lookup":
        if entities.metric is None:
            return (
                "Which measure do you mean: late-delivery rate, on-time rate, average review score, low-review rate, "
                "cancellation rate, delivery time, order count, GMV or freight share?"
            )
        return None if entities.periods else needs_period
    if intent in ("root_cause", "comparison") and not entities.periods:
        return needs_period
    return None
