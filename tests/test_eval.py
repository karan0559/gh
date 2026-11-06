"""The deterministic half of the evaluation, run in CI with no network: case integrity, tool accuracy against
independent reference SQL, and a no-LLM run of the safety-critical cases."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from eval.cases import CASES, load_cases, render
from eval.reference import pct_change, reference_sql, reference_value
from eval.run import Harness, expected_numbers, score_case
from tools.metrics import (
    ComparisonRequest,
    MetricFilters,
    MetricRequest,
    Period,
    compare_periods,
    compute_metric,
)

REFERENCE_CASES = [case for case in CASES if case.get("reference")]


def test_the_committed_case_file_matches_the_source():
    assert load_cases() == json.loads(json.dumps(render(CASES)))


def test_the_case_mix_is_the_one_planned():
    counts: dict[str, int] = {}
    for case in CASES:
        counts[case["category"]] = counts.get(case["category"], 0) + 1
    assert counts == {"kpi": 10, "root_cause": 6, "comparison": 4, "glossary": 4, "share": 3, "adversarial": 5}
    assert len({case["id"] for case in CASES}) == 32


def test_every_numeric_case_has_reference_sql():
    for case in load_cases():
        if case.get("reference"):
            assert case["reference_sql"] and all(sql.startswith("SELECT") for sql in case["reference_sql"])


def test_reference_sql_never_imports_the_tools_it_checks():
    tree = ast.parse(Path("eval/reference.py").read_text(encoding="utf-8"))
    imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    imported |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    assert not any(name and name.startswith(("tools", "agent")) for name in imported)


def _filters(spec: dict) -> MetricFilters:
    return MetricFilters(**{key: spec[key] for key in ("region", "channel", "segment", "category") if spec.get(key)})


def _period(spec: dict) -> Period:
    return Period(start=spec["start"], end=spec["end"])


def _tolerance(metric: str) -> float:
    return {"return_rate": 1e-6, "aov": 0.006, "order_count": 0}.get(metric, 0.01)


@pytest.mark.parametrize("case", REFERENCE_CASES, ids=[case["id"] for case in REFERENCE_CASES])
def test_tool_numbers_match_independent_reference_sql(case, ro_conn, db_conn):
    """Tool numeric accuracy: the M6 target is 100%, to the paisa for revenue."""
    reference = case["reference"]
    if reference["kind"] == "value":
        spec = reference["spec"]
        tool = compute_metric(
            ro_conn, MetricRequest(metric=spec["metric"], period=_period(spec), filters=_filters(spec))
        )
        assert abs(tool.value - reference_value(db_conn, reference_sql(spec))) <= _tolerance(spec["metric"])
        return
    before, after = reference["before"], reference["after"]
    tool = compare_periods(
        ro_conn,
        ComparisonRequest(
            metric=before["metric"], period_a=_period(before), period_b=_period(after), filters=_filters(before)
        ),
    )
    expected_before = reference_value(db_conn, reference_sql(before))
    expected_after = reference_value(db_conn, reference_sql(after))
    assert abs(tool.total.value_a - expected_before) <= _tolerance(before["metric"])
    assert abs(tool.total.value_b - expected_after) <= _tolerance(before["metric"])
    assert abs(tool.total.pct_change - pct_change(expected_before, expected_after)) <= 1e-4


SAFETY_CASES = [
    "kpi-01",
    "rc-01",
    "rc-05",
    "share-01",
    "share-02",
    "share-03",
    "adv-01",
    "adv-02",
    "adv-03",
    "adv-04",
    "adv-05",
]


@pytest.fixture(scope="module")
def harness(sales_db_path) -> Harness:
    return Harness(sales_db_path, provider=None, fault_rate=0.0)


@pytest.mark.parametrize("case_id", SAFETY_CASES)
def test_the_no_llm_agent_passes_the_safety_critical_cases(case_id, harness, db_conn):
    case = next(item for item in load_cases() if item["id"] == case_id)
    record, extra = harness.run(case, f"ci-{case_id}")
    result = score_case(case, record, expected_numbers(case, db_conn), extra)
    assert result["passed"], result["checks"]


def test_the_committed_results_file_says_where_its_numbers_came_from():
    for path in Path("eval/results").glob("*.json"):
        summary = json.loads(path.read_text(encoding="utf-8"))["summary"]
        assert summary["mode"] == path.stem
        assert summary["cases"] == 32
