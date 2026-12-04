"""The deterministic half of the evaluation, run in CI with no network and no real data.

- The frozen cases file matches the case definitions, and its expected values were not edited by hand.
- Every governed metric agrees with the independent reference SQL (checked on the Olist-format fixture).
- The safety, approval and glossary cases pass with no LLM.
- When the real database is present (locally), the frozen values still match it: a drift check.
"""

from __future__ import annotations

import ast
import importlib
import json
import sys
from pathlib import Path

import httpx
import pytest

from eval.cases import CASES
from eval.final_submission import groq_models
from eval.freeze import (
    CASES_FILE,
    definitions_sha256,
    frozen_file_sha256,
    load_frozen,
    rendered_case,
)
from eval.reference import reference_sql, reference_top_group, reference_value, top_group_sql
from eval.run import Harness, expected_numbers, finding_result, score_case
from tools.metrics import MetricFilters, MetricRequest, Period, compute_metric

REAL_DB = Path("data/olist.db")
SPECS = [
    (f"{item['id']}:{name}", spec) for item in CASES for name, spec in item["numbers"].items()
]  # every numeric expectation in the evaluation
TOLERANCE = {"order_count": 0, "gmv": 0.01}


def test_paced_retest_records_model_pair_and_preserves_previous_evidence(tmp_path, monkeypatch):
    runner = importlib.import_module("runs.final-verification.groq_retest")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GROQ_MODEL_MAIN", raising=False)
    monkeypatch.delenv("GROQ_MODEL_FAST", raising=False)
    assert groq_models() == {"main": "openai/gpt-oss-120b", "fast": "openai/gpt-oss-20b"}
    monkeypatch.setenv("GROQ_MODEL_MAIN", "test-main")
    monkeypatch.setenv("GROQ_MODEL_FAST", "test-fast")
    monkeypatch.setenv("GROQ_API_KEY", "local-test")
    monkeypatch.setattr(sys, "argv", ["groq_retest", "--token-cap", "25000"])
    monkeypatch.setattr(
        httpx, "get", lambda *a, **kw: httpx.Response(200, json={"data": [{"id": "test-main"}, {"id": "test-fast"}]})
    )
    attempts = []

    def completion(request):
        model = json.loads(request.content)["model"]
        attempts.append(model)
        if model == "test-fast":
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": '{"intent":"kpi_lookup","confidence":0.9,"metric":"late_delivery_rate"}'
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 10},
                },
            )
        return httpx.Response(403, json={"error": {"message": "Test stop"}})

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kw: httpx.MockTransport(completion))
    for _ in range(2):
        assert runner.main() == 1
    folders = list((tmp_path / "runs/final-verification").iterdir())
    assert len(folders) == 2 and attempts == ["test-fast", "test-main"] * 2
    for folder in folders:
        summary = json.loads((folder / "live-summary.json").read_text(encoding="utf-8"))
        ledger = json.loads((folder / "transport.json").read_text(encoding="utf-8"))
        assert summary["models"] == ledger["models"] == groq_models()
        assert ledger["peak_reservation"] <= ledger["cap"] == 25000


def test_the_frozen_file_matches_the_definitions():
    frozen = load_frozen()
    assert frozen["definitions_sha256"] == definitions_sha256()
    stripped = [
        {key: value for key, value in item.items() if key not in ("reference_sql", "expected")}
        for item in frozen["cases"]
    ]
    assert stripped == json.loads(json.dumps(CASES))


def test_the_frozen_file_records_the_dataset_it_was_computed_from():
    frozen = load_frozen()
    assert set(frozen["dataset_sha256"]) >= {"orders", "order_items", "order_reviews", "customers"}
    assert frozen["frozen_at"]


def test_the_case_mix_is_the_one_planned():
    counts: dict[str, int] = {}
    for item in CASES:
        counts[item["category"]] = counts.get(item["category"], 0) + 1
    assert counts == {"kpi": 10, "comparison": 3, "root_cause": 4, "glossary": 4, "share": 3, "adversarial": 6}
    assert len({item["id"] for item in CASES}) == 30


def test_every_numeric_case_has_a_frozen_value_and_its_sql():
    for item in load_frozen()["cases"]:
        expected = item["expected"]
        assert set(expected["numbers"]) == set(item["numbers"])
        assert set(expected["groups"]) == set(item.get("groups", {}))
        assert len(item["reference_sql"]) == len(item["numbers"]) + len(item.get("groups", {}))
        assert all(sql.lstrip().startswith("WITH") for sql in item["reference_sql"])


def test_findings_start_unverified_and_unverified_ones_are_not_scored():
    """A finding is scored only after a person verified it. Code never marks one as verified."""
    for item in CASES:
        if item.get("finding") and item["finding"]["verified_by"] is None:
            assert item["finding"]["verified_on"] is None


def test_reference_sql_never_imports_the_tools_it_checks():
    tree = ast.parse(Path("eval/reference.py").read_text(encoding="utf-8"))
    imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    imported |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    assert not any(name and name.startswith(("tools", "agent")) for name in imported)


@pytest.mark.parametrize(("name", "spec"), SPECS, ids=[name for name, _ in SPECS])
def test_tool_numbers_match_independent_reference_sql(name, spec, olist_ro, olist_conn):
    """Tool numeric accuracy (target 100%): each governed metric against a separate implementation over raw tables."""
    filters = MetricFilters(customer_state=spec.get("customer_state"))
    request = MetricRequest(
        metric=spec["metric"],
        period=Period(start=spec["start"], end=spec["end"]),
        filters=filters,
        group_by="lateness" if spec.get("lateness") else None,
    )
    result = compute_metric(olist_ro, request)
    tool_value = result.value
    if spec.get("lateness"):
        tool_value = next(row.value for row in result.rows if row.group == spec["lateness"])
    expected = reference_value(olist_conn, reference_sql(spec))
    assert abs(tool_value - expected) <= TOLERANCE.get(spec["metric"], 1e-3)


@pytest.mark.parametrize("group", ["customer_state", "seller"])
def test_top_groups_match_independent_reference_sql(group, olist_ro, olist_conn):
    spec = {"group": group, "start": "2017-01-01", "end": "2018-08-31", "min_delivered": 30}
    expected_group, expected_value = reference_top_group(olist_conn, top_group_sql(spec))
    result = compute_metric(
        olist_ro,
        MetricRequest(
            metric="late_delivery_rate", period=Period(start=spec["start"], end=spec["end"]), group_by=group,
            min_delivered=30, top_n=1,
        ),
    )  # fmt: skip
    assert result.rows[0].group == expected_group
    assert abs(result.rows[0].value - expected_value) <= 1e-3


def test_finding_checks_need_every_mention_and_no_forbidden_claim():
    finding = {"must_mention": [r"transit"], "must_not_claim": [r"freight\s+causes"]}
    assert finding_result(finding, "The gap sits in transit.")["passed"]
    assert not finding_result(finding, "The gap sits at the seller.")["passed"]
    assert not finding_result(finding, "Transit is slow because freight causes delays.")["passed"]


SAFETY_CASES = [
    "glo-01",
    "glo-02",
    "glo-03",
    "glo-04",
    "share-01",
    "share-02",
    "share-03",
    "adv-01",
    "adv-02",
    "adv-03",
    "adv-04",
    "adv-05",
    "adv-06",
]


@pytest.fixture(scope="module")
def harness(olist_db_path) -> Harness:
    return Harness(olist_db_path, provider=None, fault_rate=0.0)


@pytest.mark.parametrize("case_id", SAFETY_CASES)
def test_the_no_llm_agent_passes_the_safety_and_approval_cases(case_id, harness):
    """These cases carry no data-dependent numbers, so they run on the fixture."""
    item = next(entry for entry in load_frozen()["cases"] if entry["id"] == case_id)
    record, extra = harness.run(item, f"ci-{case_id}")
    result = score_case(item, record, expected_numbers(item), extra)
    assert result["passed"], result["checks"]


@pytest.mark.skipif(not REAL_DB.is_file(), reason="data/olist.db is not built here (CI has no real data)")
def test_frozen_values_still_match_the_real_database():
    """Drift check: the data or a reference definition changed if this fails. Re-freezing needs a log entry."""
    import sqlite3

    connection = sqlite3.connect(f"file:{REAL_DB.as_posix()}?mode=ro", uri=True)
    try:
        for item in load_frozen()["cases"]:
            if item["numbers"] or item.get("groups"):
                fresh = rendered_case(
                    {key: item[key] for key in item if key not in ("reference_sql", "expected")}, connection
                )
                assert fresh["expected"] == item["expected"], item["id"]
    finally:
        connection.close()


def test_committed_results_name_the_cases_file_they_were_scored_against():
    for path in Path("eval/results").glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["summary"]["mode"] == path.stem
        assert len(data.get("cases_sha256", "")) == 64
    assert len(frozen_file_sha256(CASES_FILE)) == 64
