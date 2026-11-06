"""The acceptance check must not be foolable, and the graph must work through the real HTTP provider code."""

from __future__ import annotations

import json
import re

import httpx
import pytest

from agent import prompts
from agent.graph import AgentDeps, RunRecord, run_question
from agent.llm import OpenAICompatibleProvider
from agent.schemas import Finding
from eval.m4_acceptance import QUESTIONS, ROOT_CAUSE, assess, drivers_found

SECRET = "acceptance-test-key"
Q3 = {"start": "2026-07-01", "end": "2026-09-30"}


@pytest.fixture(scope="module")
def fixed_record(sales_db_path) -> RunRecord:
    return run_question(ROOT_CAUSE, AgentDeps(sales_db_path), "r-test-000002")


def as_llm_run(record: RunRecord) -> RunRecord:
    response = record.response.model_copy(update={"mode": "llm"})
    response.usage.llm_calls = 5
    return record.model_copy(update={"response": response})


def by_name(checks) -> dict:
    return {check.name: check for check in checks}


def test_the_fixed_plan_cannot_pass_as_a_real_llm(fixed_record):
    checks = by_name(assess({"root_cause": fixed_record}))
    assert checks["root_cause: answered by a real LLM"].passed is False


def test_a_good_root_cause_run_passes(fixed_record):
    checks = assess({"root_cause": as_llm_run(fixed_record)})
    assert all(check.passed for check in checks), checks
    assert len(drivers_found(fixed_record)) == 4


def test_naming_a_product_without_separate_evidence_does_not_count(fixed_record):
    decomposition = next(call for call in fixed_record.tool_calls if call.tool == "decompose_change")
    weak = fixed_record.response.model_copy(
        update={
            "findings": [
                Finding(claim="P-26, C-03, CU-B001 and P-16 all matter.", evidence=[decomposition.evidence_id])
            ]
        }
    )
    assert drivers_found(fixed_record.model_copy(update={"response": weak})) == []


def test_a_driver_written_with_a_unicode_hyphen_still_counts(fixed_record):
    findings = [
        finding.model_copy(update={"claim": finding.claim.replace("P-26", "P\u201126")})
        for finding in fixed_record.response.findings
    ]
    response = fixed_record.response.model_copy(update={"findings": findings})
    assert "D1 stockout" in drivers_found(fixed_record.model_copy(update={"response": response}))


def test_a_run_flagged_for_review_fails(fixed_record):
    llm_run = as_llm_run(fixed_record)
    flagged = llm_run.response.model_copy(update={"needs_human_review": True})
    checks = by_name(assess({"root_cause": llm_run.model_copy(update={"response": flagged})}))
    assert checks["root_cause: passed verification"].passed is False


def test_a_run_with_no_dependent_step_fails(fixed_record):
    calls = [call.model_copy(update={"uses_values_from": []}) for call in fixed_record.tool_calls]
    llm_run = as_llm_run(fixed_record).model_copy(update={"tool_calls": calls})
    assert by_name(assess({"root_cause": llm_run}))["root_cause: a step used an earlier result"].passed is False


def test_the_acceptance_questions_cover_the_four_required_types():
    assert set(QUESTIONS) == {"kpi_lookup", "definition", "comparison", "root_cause"}


def test_the_whole_graph_runs_through_the_real_http_provider_code(sales_db_path):
    """Everything is real except the network: request building, JSON mode, reply parsing and token counting."""
    seen: list[dict] = []

    def reply(content: dict) -> httpx.Response:
        usage = {"prompt_tokens": 100, "completion_tokens": 20}
        message = {"role": "assistant", "content": json.dumps(content, ensure_ascii=False)}
        return httpx.Response(200, json={"choices": [{"message": message}], "usage": usage})

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {SECRET}"
        body = json.loads(request.content)
        seen.append(body)
        system, user = body["messages"][0]["content"], body["messages"][1]["content"]
        if system == prompts.INTERPRET_SYSTEM:
            return reply({"intent": "kpi_lookup", "confidence": 0.95, "metric": "net_revenue", "region": "North"})
        if system == prompts.DRAFT_SYSTEM:
            evidence = re.findall(r"compute_metric#[0-9a-f]{8}", user)[0]
            claim = {"claim": "North net revenue was ₹167.63M.", "evidence": [evidence]}
            return reply({"summary": "It was ₹167.63M.", "findings": [claim], "citations": []})
        if "Reflect:" in user:
            return reply({"assessment": "Answered.", "done": True, "steps": []})
        args = {"metric": "net_revenue", "period": Q3, "filters": {"region": "North"}}
        return reply({"assessment": "", "done": False, "steps": [{"tool": "compute_metric", "args": args}]})

    provider = OpenAICompatibleProvider(
        "mock-http",
        "https://llm.test/v1",
        SECRET,
        {"main": "main-model", "fast": "fast-model"},
        transport=httpx.MockTransport(handler),
    )
    record = run_question("What was North net revenue in Q3 2026?", AgentDeps(sales_db_path, provider), "r-test-000003")
    assert (record.response.mode, record.response.status) == ("llm", "answered")
    assert record.response.groundedness_score == 1.0
    assert record.response.usage.llm_calls == 4
    assert record.response.usage.prompt_tokens == 400
    assert [body["model"] for body in seen] == ["fast-model", "main-model", "main-model", "main-model"]
    assert all(body["response_format"] == {"type": "json_object"} for body in seen)
    assert SECRET not in json.dumps(record.model_dump(mode="json"), ensure_ascii=False)
