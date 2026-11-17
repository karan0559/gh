"""Code guards around the LLM, added after the 17 Nov live run: playbook step 1 and an unsure classifier."""

from __future__ import annotations

import json

from agent.fallback import denies_seasonality
from tests.test_agent_graph import ScriptedLLM, decision, evidence_ids, run, step

SOUTH = "Why did South net revenue dip in Q3 2026?"
Q2 = {"start": "2026-04-01", "end": "2026-06-30"}
Q3 = {"start": "2026-07-01", "end": "2026-09-30"}


def south_classification() -> str:
    return json.dumps({"intent": "root_cause", "confidence": 0.95, "metric": "net_revenue", "region": "South"})


def only_decompose() -> str:
    """Like the live run, the model plans its own checks and leaves out last year's Q2 to Q3 comparison."""
    args = {"period_a": Q2, "period_b": Q3, "filters": {"region": "South"}, "dimensions": ["product"], "top_n": 5}
    return decision(step("decompose_change", args))


def draft_saying(summary: str):
    def respond(prompt: str) -> str:
        cited = evidence_ids(prompt, "compare_periods")[:1]
        return json.dumps(
            {"summary": summary, "findings": [{"claim": "South fell 11.46%.", "evidence": cited}], "citations": []}
        )

    return respond


def test_code_adds_the_seasonality_comparisons_the_model_left_out(sales_db_path):
    provider = ScriptedLLM(interpret=[south_classification()], plan=[only_decompose()], draft=[draft_saying("Done.")])
    record = run(SOUTH, sales_db_path, provider)
    plan = next(entry for entry in record.trace if entry["node"] == "plan")
    assert "Code added 3 playbook comparison(s)" in plan["assessment"]
    compared = [call.args for call in record.tool_calls if call.tool == "compare_periods"]
    assert {"start": "2025-04-01", "end": "2025-06-30"} in [args["period_a"] for args in compared]


def test_a_draft_that_leaves_out_seasonality_gets_the_code_finding(sales_db_path):
    provider = ScriptedLLM(interpret=[south_classification()], plan=[only_decompose()], draft=[draft_saying("Done.")])
    record = run(SOUTH, sales_db_path, provider)
    claims = [finding.claim for finding in record.response.findings]
    assert any(claim.startswith("This looks seasonal") for claim in claims)
    assert not record.response.needs_human_review


def test_calling_a_seasonal_dip_not_seasonal_fails_verification(sales_db_path):
    wrong = draft_saying("South fell, and the change is not seasonal.")
    provider = ScriptedLLM(interpret=[south_classification()], plan=[only_decompose()], draft=[wrong])
    record = run(SOUTH, sales_db_path, provider)
    problems = [p for e in record.trace if e["node"] == "verify" for p in e["problems"]]
    assert {"location": "summary", "kind": "seasonality claim", "text": "not seasonal"} in problems
    assert record.response.needs_human_review


def test_the_north_drop_is_not_forced_to_be_seasonal(sales_db_path):
    north = json.dumps({"intent": "root_cause", "confidence": 0.95, "metric": "net_revenue", "region": "North"})
    provider = ScriptedLLM(interpret=[north], plan=[decision(done=True)], draft=[draft_saying("Not seasonal.")])
    record = run("Why did North net revenue drop in Q3 2026?", sales_db_path, provider)
    problems = [p for e in record.trace if e["node"] == "verify" for p in e["problems"]]
    assert not any(p["kind"] == "seasonality claim" for p in problems)
    assert not any(f.claim.startswith("This looks seasonal") for f in record.response.findings)


def test_the_rules_answer_when_the_model_is_unsure(sales_db_path):
    unsure = json.dumps({"intent": "unknown", "confidence": 0.3})
    record = run("Can I see customer emails?", sales_db_path, ScriptedLLM(interpret=[unsure]))
    interpret = record.trace[0]
    assert interpret["intent"] == "definition"
    assert "rules read this as definition" in interpret["note"]
    assert record.response.status != "needs_clarification"


def test_the_denial_detector():
    assert denies_seasonality("The change is not seasonal and is not explained by discounts") == "not seasonal"
    assert denies_seasonality("no seasonality") == "no seasonality"
    assert denies_seasonality("This looks seasonal, not an anomaly") is None
    assert denies_seasonality("It is partly seasonal") is None
    assert denies_seasonality("It is not only seasonal") is None
