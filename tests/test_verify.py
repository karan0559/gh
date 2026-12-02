"""The draft checks. A wrong number, date or citation must always be caught."""

from __future__ import annotations

import pytest

from agent.registry import ToolCall
from agent.schemas import Draft, Finding
from agent.verify import extract_quantities, resolve_evidence_ids, verify_draft

METRIC_ID = "compute_metric#aaaaaaaa"
OTHER_ID = "run_sql#bbbbbbbb"


def metric_call() -> ToolCall:
    return ToolCall(
        tool="compute_metric",
        args={},
        ok=True,
        evidence_id=METRIC_ID,
        result={
            "evidence_id": METRIC_ID,
            "value": -77498551.12,
            "pct": -31.6161,
            "rate": 0.3512,
            "count": 5,
            "zero": 0,
            "end": "2026-06-30",
            "sql": "SELECT 999999",
            "params": ["123456"],
            "flag": True,
        },
    )


def sql_call() -> ToolCall:
    return ToolCall(
        tool="run_sql",
        args={},
        ok=True,
        evidence_id=OTHER_ID,
        result={"evidence_id": OTHER_ID, "columns": ["n"], "rows": [[42]], "row_count": 1},
    )


def glossary_call() -> ToolCall:
    return ToolCall(
        tool="lookup_glossary",
        args={},
        ok=True,
        evidence_id="lookup_glossary#cccccccc",
        result={
            "evidence_id": "lookup_glossary#cccccccc",
            "hits": [{"citation": "glossary:policy", "title": "Policy", "text": "Keep records for 90 days."}],
        },
    )


def check(claim: str, evidence: list[str] | None = None, summary: str = "Done."):
    draft = Draft(summary=summary, findings=[Finding(claim=claim, evidence=evidence or [METRIC_ID])])
    return verify_draft(draft, [metric_call(), sql_call(), glossary_call()])


@pytest.mark.parametrize(
    "claim",
    [
        "Net revenue fell ₹77,498,551.12.",
        "Net revenue fell by 77498551.12.",
        "Net revenue fell ₹77.50M.",
        "Net revenue fell ₹77.50 million.",
        "Net revenue fell ₹7.75 crore.",
        "Net revenue fell ₹774.99 lakh.",
        "Net revenue fell 31.62%.",
        "Net revenue fell 31.6%.",
        "The rate was 35.12%.",
        "There were 5 weeks.",
        "The figure was 0.",
        "It ended on 2026-06-30.",
        "It ended on 30 Jun 2026.",
        "It ended on 30 June 2026.",
    ],
)
def test_grounded_claims_pass(claim):
    result = check(claim)
    assert result.passed, result.problems
    assert result.groundedness_score == 1.0


@pytest.mark.parametrize(
    ("claim", "kind"),
    [
        ("Net revenue fell ₹80.00M.", "number"),
        ("Net revenue fell ₹78.00M.", "number"),
        ("Net revenue fell 40%.", "number"),
        ("There were 6 weeks.", "number"),
        ("It ended on 2026-07-31.", "date"),
        ("It ended on 31 Jul 2026.", "date"),
    ],
)
def test_wrong_values_are_caught(claim, kind):
    result = check(claim)
    assert not result.passed
    assert [problem.kind for problem in result.problems] == [kind]
    assert result.groundedness_score < 1.0


@pytest.mark.parametrize(
    ("claim", "passes"),
    [
        ("It was ₹245.14M.", True),  # exact to the written precision
        ("It was ₹245.1M.", True),  # coarser rounding is allowed
        ("It was ₹245M.", True),
        ("It was ₹246.14M.", False),  # inside 0.5% but wrong at the written precision: caught since M5
        ("It was ₹245.15M.", False),
        ("It was ₹250M.", False),  # rounds wrongly, and is more than 0.5% away
        ("It was 245136489.", True),
        ("It was 245136490.", False),
    ],
)
def test_numbers_must_match_as_written_and_within_half_a_percent(claim, passes):
    """Mutation tests in M5 showed 0.5% alone is too loose for large values, so precision as written also counts."""
    evidence = ToolCall(
        tool="run_sql", args={}, ok=True, evidence_id=OTHER_ID, result={"evidence_id": OTHER_ID, "value": 245136489.41}
    )
    draft = Draft(summary="Done.", findings=[Finding(claim=claim, evidence=[OTHER_ID])])
    assert verify_draft(draft, [evidence]).passed is passes


def test_a_number_from_a_result_the_claim_did_not_cite_fails():
    assert not check("The count was 42.", [METRIC_ID]).passed
    assert check("The count was 42.", [OTHER_ID]).passed


def test_the_summary_may_use_any_successful_result():
    assert check("Done.", summary="The count was 42.").passed
    result = check("Done.", summary="The count was 43.")
    assert [problem.location for problem in result.problems] == ["summary"]


def test_numbers_in_sql_text_and_parameters_are_not_evidence():
    assert not check("The value was 999999.").passed
    assert not check("The value was 123456.").passed


def test_booleans_are_not_evidence():
    assert not check("The value was 1.").passed


def test_a_unique_short_evidence_id_is_expanded_without_weakening_verification():
    source = metric_call()
    short = METRIC_ID.split("#")[1]
    draft = Draft(summary="5 deliveries", findings=[Finding(claim="5 deliveries", evidence=[short])])
    resolved = resolve_evidence_ids(draft, [source, sql_call()])
    assert resolved.findings[0].evidence == [METRIC_ID]
    assert verify_draft(resolved, [source]).passed

    wrong = Draft(summary="6 deliveries", findings=[Finding(claim="6 deliveries", evidence=[short])])
    assert not verify_draft(resolve_evidence_ids(wrong, [source]), [source]).passed

    collision = sql_call().model_copy(update={"evidence_id": f"run_sql#{short}"})
    ambiguous = resolve_evidence_ids(draft, [source, collision])
    assert ambiguous.findings[0].evidence == [short]
    assert not verify_draft(ambiguous, [source, collision]).passed


def test_an_unknown_evidence_id_is_caught():
    result = check("It happened.", ["run_sql#deadbeef"])
    assert [problem.kind for problem in result.problems] == ["citation"]


def test_a_failed_call_cannot_be_cited():
    failed = ToolCall(tool="run_sql", args={}, ok=False, error_code="pii_column", error_message="no")
    draft = Draft(summary="Done.", findings=[Finding(claim="It happened.", evidence=["run_sql#failed00"])])
    assert not verify_draft(draft, [failed]).passed


def test_only_retrieved_glossary_documents_can_be_cited():
    assert check("Records are kept.", ["glossary:policy"]).passed
    assert not check("Records are kept.", ["glossary:invented"]).passed
    invented = Draft(summary="Done.", citations=["glossary:invented"])
    assert not verify_draft(invented, [glossary_call()]).passed


def test_numbers_in_a_cited_document_are_evidence():
    assert check("Records are kept for 90 days.", ["glossary:policy"]).passed
    assert not check("Records are kept for 91 days.", ["glossary:policy"]).passed


def test_a_finding_must_cite_something():
    with pytest.raises(ValueError):
        Finding(claim="Unsupported.", evidence=[])


@pytest.mark.parametrize(
    "text",
    [
        "Seller 4a3ca9315b744ce9f8e9374361493884 in Q3 2026, H1 2018, 2018-03 and 2018-Q1",
        "FY2026 and Mar 2026 and 2025",
        "Evidence compare_periods#caf72a70 and glossary:late_delivery_rate, with 1-2 star and 5-star reviews",
        "On 2026-06-30 and on 30 Jun 2026",
    ],
)
def test_ids_periods_and_dates_are_not_quantities(text):
    assert extract_quantities(text) == []


def test_unicode_hyphens_in_ids_are_not_read_as_numbers():
    """Found in a real run: gpt-oss wrote IDs and ratings with non-breaking hyphens."""
    assert extract_quantities("1\u20112 star reviews and 2018\u201103") == []
    assert check("It ended on 2026\u201106\u201130.").passed


def test_scale_words_are_applied_only_to_whole_words():
    assert extract_quantities("₹5M")[0].value == 5_000_000
    assert extract_quantities("5 months")[0].value == 5
    assert extract_quantities("5 b2b customers")[0].value == 5
    assert extract_quantities("₹2 crore")[0].value == 20_000_000


def test_groundedness_score_counts_the_share_that_passed():
    draft = Draft(
        summary="Done.",
        findings=[Finding(claim="There were 5 weeks and 6 months.", evidence=[METRIC_ID])],
    )
    result = verify_draft(draft, [metric_call()])
    assert result.checked == 3  # two numbers and one citation
    assert result.groundedness_score == pytest.approx(2 / 3, abs=0.0001)


@pytest.mark.parametrize(
    ("claim", "passes"),
    [
        ("Refunds rose ₹0.55M.", True),  # correct rounding of ₹554,338, 0.8% off: wrongly held for review on 17 Nov
        ("Refunds rose ₹0.554M.", True),
        ("Refunds rose ₹0.56M.", False),  # wrong at the written precision
        ("Refunds rose ₹0.6M.", False),  # one significant digit and 8% off
        ("Refunds rose ₹0.5M.", False),
    ],
)
def test_a_small_figure_rounded_correctly_passes(claim, passes):
    evidence = ToolCall(
        tool="run_sql", args={}, ok=True, evidence_id=OTHER_ID, result={"evidence_id": OTHER_ID, "value": -554338.03}
    )
    draft = Draft(summary="Done.", findings=[Finding(claim=claim, evidence=[OTHER_ID])])
    assert verify_draft(draft, [evidence]).passed is passes


@pytest.mark.parametrize(
    ("text", "passes"),
    [
        ("The mix effect was -0.31 points.", True),  # 0.312 rounded correctly: held for review on 21 Nov, real LLM
        ("The mix effect was -0.312 points.", True),
        ("The mix effect was -0.32 points.", False),  # wrong at the written precision
        ("The mix effect was -0.3 points.", False),  # one significant digit and 4% off
    ],
)
def test_a_small_figure_with_decimals_rounded_correctly_passes(text, passes):
    call = ToolCall(
        tool="explain_rate_change",
        args={},
        ok=True,
        evidence_id="explain_rate_change#dddddddd",
        result={"evidence_id": "explain_rate_change#dddddddd", "total": {"mix_effect": -0.312}},
    )
    draft = Draft(summary="Done.", findings=[Finding(claim=text, evidence=[call.evidence_id])])
    assert verify_draft(draft, [call]).passed is passes
