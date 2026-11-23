"""Code guards around the LLM, added after the 17 Nov live run: playbook step 1 and an unsure classifier.

Neither the real data nor the fixture has a seasonal change to test against, so the seasonality rules are checked on
constructed comparison results here, and on the graph with a scripted model.
"""

from __future__ import annotations

import json

from agent.entities import extract_entities, resolve_periods
from agent.fallback import denies_seasonality, seasonal_finding
from agent.graph import _seasonality_contradiction
from agent.registry import ToolCall
from agent.schemas import Draft, Finding
from tests.test_agent_graph import ScriptedLLM, decision, run, step

HEADLINE = "Why did the late-delivery rate rise in Q2 2018?"
PLAIN_DRAFT = json.dumps({"summary": "Done.", "findings": [], "citations": []})


def entities():
    return resolve_periods(extract_entities(HEADLINE), "root_cause")


def comparison(evidence: str, a: tuple[str, str], b: tuple[str, str], value_a: float, value_b: float) -> ToolCall:
    change = round(value_b - value_a, 4)
    return ToolCall(
        tool="compare_periods",
        args={},
        ok=True,
        evidence_id=evidence,
        result={
            "evidence_id": evidence,
            "metric": "late_delivery_rate",
            "unit": "percent",
            "period_a": {"start": a[0], "end": a[1]},
            "period_b": {"start": b[0], "end": b[1]},
            "group_by": None,
            "total": {"group": "total", "value_a": value_a, "value_b": value_b, "change": change,
                      "pct_change": round(change / value_a * 100, 4)},
            "rows": [],
        },
    )  # fmt: skip


Q1_17, Q2_17 = ("2017-01-01", "2017-03-31"), ("2017-04-01", "2017-06-30")
Q1_18, Q2_18 = ("2018-01-01", "2018-03-31"), ("2018-04-01", "2018-06-30")


def calls(last_year_rise: float, against_last_year: float) -> list[ToolCall]:
    """Q1 to Q2 2018 rises 1 point; Q1 to Q2 2017 rose by last_year_rise; Q2 2018 is against_last_year above Q2 2017."""
    q2_17 = 5.0 * (1 + against_last_year / 100) ** -1
    return [
        comparison("compare_periods#00000001", Q1_18, Q2_18, 4.0, 5.0),
        comparison("compare_periods#00000002", Q1_17, Q2_17, q2_17 - last_year_rise, q2_17),
        comparison("compare_periods#00000003", Q2_17, Q2_18, q2_17, 5.0),
    ]


def test_a_repeat_of_last_years_move_at_the_same_level_is_seasonal():
    finding = seasonal_finding(entities(), calls(last_year_rise=1.0, against_last_year=2.0))
    assert finding is not None and finding.claim.startswith("This looks seasonal")
    assert set(finding.evidence) == {"compare_periods#00000002", "compare_periods#00000003"}


def test_a_move_that_did_not_happen_last_year_is_not_seasonal():
    assert seasonal_finding(entities(), calls(last_year_rise=-1.0, against_last_year=2.0)) is None


def test_a_level_far_from_last_year_is_not_seasonal():
    assert seasonal_finding(entities(), calls(last_year_rise=1.0, against_last_year=40.0)) is None


def test_calling_a_seasonal_change_not_seasonal_fails_verification():
    state = {
        "intent": "root_cause",
        "entities": entities().model_dump(mode="json"),
        "tool_calls": [call.model_dump(mode="json") for call in calls(1.0, 2.0)],
    }
    wrong = Draft(summary="It rose, and the change is not seasonal.", findings=[])
    problem = _seasonality_contradiction(state, wrong)
    assert problem is not None and (problem.location, problem.kind) == ("summary", "seasonality claim")
    right = Draft(summary="It rose.", findings=[Finding(claim="It looks seasonal.", evidence=["x"])])
    assert _seasonality_contradiction(state, right) is None


def test_code_adds_the_comparisons_the_model_left_out(olist_db_path):
    """The model plans only a seller split. Code adds the change itself and last year's comparison."""
    q1, q2 = {"start": "2018-01-01", "end": "2018-03-31"}, {"start": "2018-04-01", "end": "2018-06-30"}
    only_split = decision(
        step(
            "explain_rate_change",
            {"metric": "late_delivery_rate", "period_a": q1, "period_b": q2, "dimension": "seller"},
        )
    )
    classification = json.dumps({"intent": "root_cause", "confidence": 0.95, "metric": "late_delivery_rate"})
    record = run(
        HEADLINE, olist_db_path, ScriptedLLM(interpret=[classification], plan=[only_split], draft=[PLAIN_DRAFT])
    )
    plan = next(entry for entry in record.trace if entry["node"] == "plan")
    assert "Code added 3 playbook step(s)" in plan["assessment"]
    compared = [call.args["period_a"] for call in record.tool_calls if call.tool == "compare_periods"]
    assert {"start": "2017-01-01", "end": "2017-03-31"} in compared  # the same two quarters a year earlier


def test_the_rules_answer_when_the_model_is_unsure(olist_db_path):
    unsure = json.dumps({"intent": "unknown", "confidence": 0.3})
    record = run("Can I see customer emails?", olist_db_path, ScriptedLLM(interpret=[unsure], draft=[PLAIN_DRAFT]))
    interpret = record.trace[0]
    assert interpret["intent"] == "definition"
    assert "rules read this as definition" in interpret["note"]
    assert record.response.status != "needs_clarification"


def test_the_denial_detector():
    assert denies_seasonality("The change is not seasonal and is not explained by freight") == "not seasonal"
    assert denies_seasonality("no seasonality") == "no seasonality"
    assert denies_seasonality("This looks seasonal, not an anomaly") is None
    assert denies_seasonality("It is partly seasonal") is None
    assert denies_seasonality("It is not only seasonal") is None


def test_a_change_question_with_nothing_to_compare_is_answered_as_a_lookup(olist_db_path):
    """On 21 Nov the real model called this a root cause; with no period that cannot run, so it asked for one."""
    root_cause = json.dumps({"intent": "root_cause", "confidence": 0.9, "metric": "avg_review_score"})
    record = run(
        "How much lower are review scores when an order arrives late?",
        olist_db_path,
        ScriptedLLM(interpret=[root_cause], draft=[PLAIN_DRAFT]),
    )
    assert record.trace[0]["intent"] == "kpi_lookup"
    assert "answered as a lookup" in record.trace[0]["note"]
    assert record.response.status != "needs_clarification"


def test_code_adds_the_state_gap_steps_the_model_left_out(olist_db_path):
    classification = json.dumps({"intent": "root_cause", "confidence": 0.9, "metric": "late_delivery_rate"})
    record = run(
        "Why are deliveries to RJ late so much more often than deliveries to SP?",
        olist_db_path,
        ScriptedLLM(interpret=[classification], plan=[decision(done=True)], draft=[PLAIN_DRAFT]),
    )
    tools = [call.tool for call in record.tool_calls]
    assert "compute_metric" in tools and "check_delivery_stage" in tools
