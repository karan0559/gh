"""Running tools for the agent: typed errors, trimmed digests, and no route to PII or order notes."""

from __future__ import annotations

import json

from agent.registry import AGENT_MAX_SQL_ROWS, MAX_DIGEST_ROWS, REGISTRY, digest_call, execute_tool, schema_hint

Q3 = {"start": "2026-07-01", "end": "2026-09-30"}
Q2 = {"start": "2026-04-01", "end": "2026-06-30"}


def test_the_tool_list_is_fixed_and_has_no_write_tool_yet():
    assert set(REGISTRY) == {
        "get_schema",
        "lookup_glossary",
        "compute_metric",
        "compare_periods",
        "decompose_change",
        "check_evidence",
        "run_sql",
        "calc",
    }


def test_a_successful_call_keeps_its_evidence_id_and_full_result(sales_db_path):
    call = execute_tool(sales_db_path, "compute_metric", {"metric": "order_count", "period": Q3})
    assert call.ok
    assert call.evidence_id.startswith("compute_metric#")
    assert call.result["evidence_id"] == call.evidence_id
    assert call.result["value"] > 0


def test_invalid_args_become_a_typed_error_not_an_exception(sales_db_path):
    call = execute_tool(sales_db_path, "compute_metric", {"metric": "profit", "period": Q3})
    assert (call.ok, call.error_code) == (False, "invalid_request")
    assert "metric" in call.error_message


def test_an_unknown_tool_is_refused(sales_db_path):
    call = execute_tool(sales_db_path, "send_report_email", {"to": "a@b.example"})
    assert (call.ok, call.error_code) == (False, "unknown_tool")


def test_pii_and_notes_come_back_as_typed_rejections(sales_db_path):
    pii = execute_tool(sales_db_path, "run_sql", {"query": "SELECT email FROM customers"})
    assert (pii.ok, pii.error_code) == (False, "pii_column")
    notes = execute_tool(sales_db_path, "run_sql", {"query": "SELECT notes FROM orders"})
    assert (notes.ok, notes.error_code) == (False, "forbidden_column")


def test_the_agent_gets_a_smaller_row_limit_by_default(sales_db_path):
    call = execute_tool(sales_db_path, "run_sql", {"query": "SELECT order_id FROM orders"})
    assert call.result["row_count"] == AGENT_MAX_SQL_ROWS


def test_tools_without_a_database_still_work(tmp_path):
    missing = tmp_path / "none.db"
    assert execute_tool(missing, "calc", {"expression": "2 + 3"}).result["value"] == 5
    assert execute_tool(missing, "lookup_glossary", {"term": "net revenue"}).ok


def test_every_tool_has_a_digest(sales_db_path):
    calls = [
        ("compute_metric", {"metric": "net_revenue", "period": Q3, "group_by": "region"}),
        ("compare_periods", {"metric": "net_revenue", "period_a": Q2, "period_b": Q3, "group_by": "region"}),
        ("decompose_change", {"period_a": Q2, "period_b": Q3, "dimensions": ["channel"]}),
        ("run_sql", {"query": "SELECT region_name FROM regions"}),
        ("check_evidence", {"check": "campaigns", "period_a": Q2, "period_b": Q3}),
        ("lookup_glossary", {"term": "net revenue"}),
        ("calc", {"expression": "1 + 1"}),
        ("get_schema", {"table": "regions"}),
    ]
    assert {tool for tool, _ in calls} == set(REGISTRY)
    for tool, args in calls:
        call = execute_tool(sales_db_path, tool, args)
        digest = json.loads(digest_call(call))
        assert digest["evidence_id"] == call.evidence_id, tool
        assert "sql" not in digest, tool


def test_digests_trim_long_results_and_say_how_many_rows_exist(sales_db_path):
    call = execute_tool(
        sales_db_path,
        "compare_periods",
        {"metric": "net_revenue", "period_a": Q2, "period_b": Q3, "group_by": "product"},
    )
    digest = json.loads(digest_call(call))
    assert len(digest["rows"]) == MAX_DIGEST_ROWS
    assert digest["rows_total"] == 30


def test_a_cut_off_sql_digest_warns_the_model(sales_db_path):
    digest = json.loads(digest_call(execute_tool(sales_db_path, "run_sql", {"query": "SELECT order_id FROM orders"})))
    assert "Only 20 of 200 rows" in digest["warning"]
    small = json.loads(
        digest_call(execute_tool(sales_db_path, "run_sql", {"query": "SELECT region_name FROM regions"}))
    )
    assert "warning" not in small


def test_digest_of_a_failure_keeps_the_error_for_the_planner(sales_db_path):
    digest = json.loads(digest_call(execute_tool(sales_db_path, "run_sql", {"query": "DROP TABLE orders"})))
    assert digest["error"] == "not_select"
    assert digest["tool"] == "run_sql"


def test_schema_hint_hides_pii_and_notes(sales_db_path):
    hint = schema_hint(sales_db_path)
    assert "inventory_weekly(" in hint
    assert "stock_on_hand" in hint
    for hidden in ("email", "phone", "customer_name", "notes", "column_metadata"):
        assert hidden not in hint
