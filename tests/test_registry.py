"""Running tools for the agent: typed errors, trimmed digests, and no route to personal data or review text."""

from __future__ import annotations

import json

from agent.registry import AGENT_MAX_SQL_ROWS, MAX_DIGEST_ROWS, REGISTRY, digest_call, execute_tool, schema_hint

Q1 = {"start": "2018-01-01", "end": "2018-03-31"}
Q4 = {"start": "2017-10-01", "end": "2017-12-31"}


def test_the_tool_list_is_fixed_and_has_no_write_tool():
    assert set(REGISTRY) == {
        "get_schema",
        "lookup_glossary",
        "compute_metric",
        "compare_periods",
        "explain_rate_change",
        "check_delivery_stage",
        "run_sql",
        "calc",
    }


def test_a_successful_call_keeps_its_evidence_id_and_full_result(olist_db_path):
    call = execute_tool(olist_db_path, "compute_metric", {"metric": "order_count", "period": Q1})
    assert call.ok
    assert call.evidence_id.startswith("compute_metric#")
    assert call.result["evidence_id"] == call.evidence_id
    assert call.result["value"] > 0


def test_invalid_args_become_a_typed_error_not_an_exception(olist_db_path):
    call = execute_tool(olist_db_path, "compute_metric", {"metric": "net_revenue", "period": Q1})
    assert (call.ok, call.error_code) == (False, "invalid_request")
    assert "metric" in call.error_message


def test_an_unknown_tool_is_refused(olist_db_path):
    call = execute_tool(olist_db_path, "send_report_email", {"to": "a@b.example"})
    assert (call.ok, call.error_code) == (False, "unknown_tool")


def test_personal_data_and_review_text_come_back_as_typed_rejections(olist_db_path):
    pii = execute_tool(olist_db_path, "run_sql", {"query": "SELECT customer_city FROM customers"})
    assert (pii.ok, pii.error_code) == (False, "pii_column")
    text = execute_tool(olist_db_path, "run_sql", {"query": "SELECT review_comment_message FROM order_reviews"})
    assert (text.ok, text.error_code) == (False, "forbidden_column")


def test_the_agent_gets_a_smaller_row_limit_by_default(olist_db_path):
    call = execute_tool(olist_db_path, "run_sql", {"query": "SELECT order_id FROM orders"})
    assert call.result["row_count"] == AGENT_MAX_SQL_ROWS


def test_tools_without_a_database_still_work(tmp_path):
    missing = tmp_path / "none.db"
    assert execute_tool(missing, "calc", {"expression": "2 + 3"}).result["value"] == 5
    assert execute_tool(missing, "lookup_glossary", {"term": "late delivery rate"}).ok


def test_every_tool_has_a_digest(olist_db_path):
    calls = [
        ("compute_metric", {"metric": "late_delivery_rate", "period": Q1, "group_by": "customer_state"}),
        ("compare_periods", {"metric": "late_delivery_rate", "period_a": Q4, "period_b": Q1, "group_by": "month"}),
        (
            "explain_rate_change",
            {"metric": "late_delivery_rate", "period_a": Q4, "period_b": Q1, "dimension": "seller"},
        ),
        ("check_delivery_stage", {"period": Q1, "group_by": "customer_state"}),
        ("run_sql", {"query": "SELECT customer_state, COUNT(*) AS n FROM order_facts GROUP BY customer_state"}),
        ("lookup_glossary", {"term": "late delivery rate"}),
        ("calc", {"expression": "1 + 1"}),
        ("get_schema", {"table": "order_facts"}),
    ]
    assert {tool for tool, _ in calls} == set(REGISTRY)
    for tool, args in calls:
        call = execute_tool(olist_db_path, tool, args)
        assert call.ok, (tool, call.error_message)
        digest = json.loads(digest_call(call))
        assert digest["evidence_id"] == call.evidence_id, tool
        assert "sql" not in digest, tool


def test_seller_digests_carry_the_counting_note(olist_db_path):
    call = execute_tool(
        olist_db_path, "compute_metric", {"metric": "late_delivery_rate", "period": Q1, "group_by": "seller"}
    )
    assert "counts for both" in json.loads(digest_call(call))["grain_note"]


def test_digests_trim_long_results_and_say_how_many_rows_exist(olist_db_path):
    call = execute_tool(
        olist_db_path,
        "compute_metric",
        {"metric": "order_count", "period": {"start": "2017-01-01", "end": "2018-08-31"}, "group_by": "month"},
    )
    digest = json.loads(digest_call(call))
    assert len(digest["rows"]) == MAX_DIGEST_ROWS
    assert digest["rows_total"] == 20


def test_a_cut_off_sql_digest_warns_the_model(olist_db_path):
    digest = json.loads(digest_call(execute_tool(olist_db_path, "run_sql", {"query": "SELECT order_id FROM orders"})))
    assert "Only 20 of 200 rows" in digest["warning"]
    small = json.loads(
        digest_call(execute_tool(olist_db_path, "run_sql", {"query": "SELECT seller_id FROM sellers LIMIT 3"}))
    )
    assert "warning" not in small


def test_digest_of_a_failure_keeps_the_error_for_the_planner(olist_db_path):
    digest = json.loads(digest_call(execute_tool(olist_db_path, "run_sql", {"query": "DROP TABLE orders"})))
    assert digest["error"] == "not_select"
    assert digest["tool"] == "run_sql"


def test_schema_hint_hides_personal_data_and_review_text(olist_db_path):
    hint = schema_hint(olist_db_path)
    assert "order_facts(" in hint and "is_late" in hint
    for hidden in (
        "customer_unique_id",
        "customer_city",
        "review_comment",
        "customer_zip",
        "column_metadata",
        "geolocation",
    ):
        assert hidden not in hint
