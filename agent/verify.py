"""Check a draft against the tool results: every number and date must be in the evidence, and every citation real.

This proves a number exists in a cited result. It does not prove the sentence interprets the number correctly,
and it ignores sign, so "fell 5%" passes against a rise of 5%. See "What can your hallucination check not catch?"
in docs/PLAN.md. M5 adds the mutation tests and the injection and policy checks.
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Iterable, Sequence
from typing import Any

from pydantic import BaseModel, Field

from agent.registry import ToolCall
from agent.schemas import Draft

NUMERIC_TOLERANCE = 0.005
SKIPPED_KEYS = frozenset({"sql", "query_executed", "params", "params_a", "params_b"})

_MONTHS = {name: i for i, name in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_LONG_DATE = re.compile(r"\b(\d{1,2})\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})\b")
# Not quantities: seller and order IDs (32 hex characters, which contain digits), evidence IDs, citations, quarters,
# halves, years, month names with a year, and star labels such as "1-2 star" or "5-star", which name a rating band.
_NOT_A_QUANTITY = re.compile(
    r"\b[0-9a-f]{32}\b|\b20\d{2}-(?:\d{2}|Q[1-4])\b|\bQ[1-4]\b|\bH[12]\b|\bFY\s*\d{2,4}\b|\b[a-z_]+#[0-9a-f]{8}\b"
    r"|\bglossary:\w+\b"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+20\d{2}\b|\b20\d{2}\b"
    r"|\b[1-5](?:\s*(?:-|to|or)\s*[1-5])?[\s-]stars?\b",
    re.I,
)
_NUMBER = re.compile(
    r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*(%|percent\b|crores?\b|cr\b|lakhs?\b|lacs?\b|million\b|mn\b|m\b|thousand\b|k\b|"
    r"billion\b|bn\b|b\b)?",
    re.I,
)
_SCALES = {
    "cr": 1e7,
    "crore": 1e7,
    "crores": 1e7,
    "lakh": 1e5,
    "lakhs": 1e5,
    "lac": 1e5,
    "lacs": 1e5,
    "million": 1e6,
    "mn": 1e6,
    "m": 1e6,
    "thousand": 1e3,
    "k": 1e3,
    "billion": 1e9,
    "bn": 1e9,
    "b": 1e9,
}


class Quantity(BaseModel):
    raw: str
    value: float
    is_percent: bool
    precision: float = Field(description="Half a unit of the last digit written, e.g. 0.005M for ₹245.14M.")
    significant: int = Field(default=0, description="Significant digits written: 2 for ₹0.55M, 5 for ₹245.14M.")
    scaled: bool = Field(default=False, description="Written with a scale word such as M, lakh or crore.")
    decimals: int = Field(default=0, description="Digits written after the decimal point: 2 for 0.31.")


class Problem(BaseModel):
    location: str
    kind: str = Field(description="number, date or citation")
    text: str


class Verification(BaseModel):
    passed: bool
    groundedness_score: float
    checked: int
    problems: list[Problem]


_DASHES = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2212": "-"})


def normalise(text: str) -> str:
    """Models often write non-breaking hyphens and spaces, which would hide IDs and numbers from the checks."""
    return text.translate(_DASHES).replace("\u202f", " ").replace("\u00a0", " ")


def _dates_in(text: str) -> tuple[list[str], str]:
    """Return the dates in the text as ISO strings, and the text with those dates removed."""
    dates = _ISO_DATE.findall(text)
    remaining = _ISO_DATE.sub(" ", text)

    def replace(match: re.Match[str]) -> str:
        month = _MONTHS.get(match[2][:3].lower())
        if month is None:
            return match[0]
        try:
            dates.append(datetime.date(int(match[3]), month, int(match[1])).isoformat())
        except ValueError:
            return match[0]
        return " "

    return dates, _LONG_DATE.sub(replace, remaining)


def extract_quantities(text: str) -> list[Quantity]:
    """Find the numbers a sentence states as facts. IDs, years, quarters and dates are not quantities."""
    _, without_dates = _dates_in(normalise(text))
    cleaned = _NOT_A_QUANTITY.sub(" ", without_dates)
    quantities = []
    for match in _NUMBER.finditer(cleaned):
        unit = (match[2] or "").lower()
        number = float(match[1].replace(",", ""))
        is_percent = unit in ("%", "percent")
        scale = _SCALES.get(unit, 1.0)
        decimals = len(match[1].split(".")[1]) if "." in match[1] else 0
        quantities.append(
            Quantity(
                raw=match[0].strip(),
                value=number * scale,
                is_percent=is_percent,
                precision=0.5 * 10**-decimals * scale,
                significant=len(match[1].replace(",", "").replace(".", "").lstrip("0")),
                scaled=scale > 1,
                decimals=decimals,
            )
        )
    return quantities


def _walk(value: Any) -> Iterable[Any]:
    if isinstance(value, dict):
        for key, item in value.items():
            if key not in SKIPPED_KEYS:
                yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)
    else:
        yield value


def _document_numbers(result: dict[str, Any]) -> list[float]:
    """Numbers inside a retrieved document are evidence too, for example a policy's limit."""
    return [
        quantity.value for hit in result.get("hits", []) for quantity in extract_quantities(str(hit.get("text", "")))
    ]


def _evidence_values(results: Iterable[dict[str, Any]]) -> tuple[list[float], set[str]]:
    numbers: list[float] = []
    strings: set[str] = set()
    for result in results:
        numbers += _document_numbers(result)
        for value in _walk(result):
            if isinstance(value, bool):
                continue
            if isinstance(value, (int, float)):
                numbers.append(abs(float(value)))
            elif isinstance(value, str):
                strings.add(value)
                # A document may write "1 October 2024". Its ISO form counts as evidence for a date in a claim.
                strings.update(_dates_in(value)[0])
    return numbers, strings


def _close(quantity: Quantity, actual: float) -> bool:
    """Equal to the evidence when rounded the way the sentence wrote it, and not a crude one-digit rounding.

    Rounding as written was added after mutation tests: 0.5% of ₹245.14M is ₹1.2M, so ₹246.14M passed. Now ₹245.14M
    must be within ₹0.005M, while '₹110M' may still stand for 110.02M. An amount with a scale word and two or more
    significant digits may be off by more than 0.5% only through correct rounding: '₹0.55M' for ₹554,338 is right
    (0.8% off). Otherwise 0.5% still applies, so '₹0.6M' for ₹554,338 (8% off) fails, and a bare '11' cannot stand for
    10.6, which mutation tests showed would let more wrong counts match unrelated evidence.
    """
    if actual == 0:
        return quantity.value == 0
    difference = abs(quantity.value - actual)
    if difference > quantity.precision * (1 + 1e-9):
        return False
    # Correct rounding at the written precision also passes for a figure written with decimals or a scale word and
    # two or more significant digits: "0.31" for 0.312 (21 Nov, real LLM, case rc-01). A bare "11" for 10.6 or a
    # coarse "0.3" for 0.312 still needs 0.5%.
    rounded_as_written = (quantity.scaled or quantity.decimals > 0) and quantity.significant >= 2
    return difference <= NUMERIC_TOLERANCE * actual or rounded_as_written


def number_is_grounded(quantity: Quantity, numbers: Sequence[float]) -> bool:
    """Signs are ignored, because a sentence says 'fell 5%' for -5. A percentage may also be a stored fraction."""
    if any(_close(quantity, number) for number in numbers):
        return True
    return quantity.is_percent and any(_close(quantity, number * 100) for number in numbers)


def _date_is_grounded(date: str, strings: set[str]) -> bool:
    return any(date in text for text in strings)


def _check_text(location: str, text: str, numbers: Sequence[float], strings: set[str]) -> tuple[int, list[Problem]]:
    dates, _ = _dates_in(normalise(text))
    quantities = extract_quantities(text)
    problems = [
        Problem(location=location, kind="number", text=quantity.raw)
        for quantity in quantities
        if not number_is_grounded(quantity, numbers)
    ]
    problems += [
        Problem(location=location, kind="date", text=date) for date in dates if not _date_is_grounded(date, strings)
    ]
    return len(quantities) + len(dates), problems


def resolve_evidence_ids(draft: Draft, calls: Sequence[ToolCall]) -> Draft:
    """Expand an exact short ID only when it identifies one successful result in this run."""
    by_suffix: dict[str, set[str]] = {}
    for call in calls:
        if call.ok and call.result and call.evidence_id:
            _, separator, suffix = call.evidence_id.partition("#")
            if separator:
                by_suffix.setdefault(suffix, set()).add(call.evidence_id)
    aliases = {suffix: next(iter(ids)) for suffix, ids in by_suffix.items() if len(ids) == 1}
    if not aliases:
        return draft
    findings = [
        finding.model_copy(update={"evidence": [aliases.get(item, item) for item in finding.evidence]})
        for finding in draft.findings
    ]
    return draft.model_copy(
        update={"findings": findings, "citations": [aliases.get(item, item) for item in draft.citations]}
    )


def verify_draft(draft: Draft, calls: Sequence[ToolCall]) -> Verification:
    """Findings must be supported by the evidence they cite. The summary may draw on any successful call."""
    by_id = {call.evidence_id: call.result for call in calls if call.ok and call.evidence_id and call.result}
    citations = _known_citations(calls)
    documents = [call.result for call in calls if call.ok and call.tool == "lookup_glossary" and call.result]
    problems: list[Problem] = []
    checked = failed = 0

    all_numbers, all_strings = _evidence_values(by_id.values())
    count, found = _check_text("summary", draft.summary, all_numbers, all_strings)
    checked += count
    failed += len(found)
    problems += found

    for index, finding in enumerate(draft.findings):
        location = f"findings[{index}]"
        unknown = [item for item in finding.evidence if item not in by_id and item not in citations]
        problems += [Problem(location=location, kind="citation", text=item) for item in unknown]
        cited_results = [by_id[item] for item in finding.evidence if item in by_id]
        cited_documents = [
            document for document in documents if any(hit["citation"] in finding.evidence for hit in document["hits"])
        ]
        numbers, strings = _evidence_values([*cited_results, *cited_documents])
        count, found = _check_text(location, finding.claim, numbers, strings)
        checked += count + len(finding.evidence)
        failed += len(found) + len(unknown)
        problems += found

    for item in draft.citations:
        checked += 1
        if item not in citations and item not in by_id:
            failed += 1
            problems.append(Problem(location="citations", kind="citation", text=item))

    score = 1.0 if checked == 0 else round((checked - failed) / checked, 4)
    return Verification(passed=not problems, groundedness_score=score, checked=checked, problems=problems)


def _known_citations(calls: Sequence[ToolCall]) -> set[str]:
    """Only documents a lookup actually returned can be cited."""
    return {
        hit["citation"]
        for call in calls
        if call.ok and call.tool == "lookup_glossary" and call.result
        for hit in call.result["hits"]
    }
