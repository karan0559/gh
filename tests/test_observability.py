"""C3: one request ID through the response, trace, audit row and log lines, plus metrics and /v1/stats."""

from __future__ import annotations

import io
import json
import logging

import pytest

from api.observability import JsonFormatter, cost_formula, estimate_cost, percentile, request_context
from tests.test_api import ANALYST, APPROVER, QUESTION, SHARE_INSIDE, ask, decide, make_client, pending_action, wait_for


@pytest.fixture()
def log_lines():
    """Format at emit time, as production does: the request ID lives in a context variable."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("insightpilot")
    previous = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    yield lambda: [json.loads(line) for line in stream.getvalue().splitlines()]
    logger.removeHandler(handler)
    logger.setLevel(previous)


@pytest.fixture()
def client(tmp_path, sales_db_path):
    return make_client(tmp_path, sales_db_path)


def test_one_request_id_reaches_the_response_trace_audit_and_every_run_log_line(client, log_lines):
    accepted = client.post("/v1/requests", json={"question": SHARE_INSIDE, "use_llm": False}, headers=ANALYST)
    request_id = accepted.json()["request_id"]
    assert accepted.headers["x-request-id"] == request_id

    job = wait_for(client, request_id)
    approval_id = pending_action(job)["approval_id"]
    assert decide(client, approval_id, {"action": "approve"}).status_code == 200
    done = wait_for(client, request_id, ("done", "error"))

    assert done["request_id"] == done["result"]["response"]["request_id"] == request_id
    assert {entry["request_id"] for entry in done["trace"]} == {request_id}
    assert {entry["request_id"] for entry in done["result"]["trace"]} == {request_id}
    audit = client.get(f"/v1/audit?request_id={request_id}", headers=APPROVER).json()
    assert audit and {row["request_id"] for row in audit} == {request_id}

    lines = log_lines()
    events = {line["message"] for line in lines if line["request_id"] == request_id}
    assert {"http_request", "run_started", "run_step", "run_finished", "run_resumed"} <= events
    run_events = ("run_started", "run_step", "run_finished", "run_resumed")
    assert all(line["request_id"] == request_id for line in lines if line["message"] in run_events)
    mail = [line for line in lines if line.get("path") == "/mock/email/send"]
    assert mail and all(line["request_id"] == request_id for line in mail)


def test_every_log_line_has_a_request_id_key():
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "outside any request", None, None)
    assert json.loads(JsonFormatter().format(record))["request_id"] is None
    with request_context("r-abc"):
        assert json.loads(JsonFormatter().format(record))["request_id"] == "r-abc"


def test_a_client_cannot_choose_the_request_id_written_to_the_logs(client):
    response = client.get("/v1/config", headers={"X-Request-ID": 'evil"\n{"forged":1}'})
    assert response.headers["x-request-id"].startswith("h-")


def test_each_request_records_tokens_cost_latency_and_tool_calls(client):
    metrics = ask(client, QUESTION)["metrics"]
    assert metrics["mode"] == "fixed_plan" and metrics["status"] == "done"
    assert (metrics["prompt_tokens"], metrics["completion_tokens"], metrics["cost_usd"]) == (0, 0, 0)
    assert metrics["tool_calls"] > 0 and metrics["latency_seconds"] > 0
    assert "prompt_tokens" in metrics["cost_formula"]


def test_a_resumed_run_does_not_count_the_wait_for_a_human_as_latency(client):
    job = ask(client, SHARE_INSIDE)
    before = job["metrics"]["latency_seconds"]
    decide(client, pending_action(job)["approval_id"], {"action": "approve"})
    done = wait_for(client, job["request_id"], ("done", "error"))
    assert done["metrics"]["latency_seconds"] == before
    assert done["metrics"]["status"] == "done"


def test_stats_aggregates_counts_and_percentiles(client):
    ask(client, QUESTION)
    ask(client, "What is net revenue?")
    stats = client.get("/v1/stats", headers=ANALYST).json()
    assert stats["requests"] == 2 and stats["by_status"] == {"done": 2} and stats["by_mode"] == {"fixed_plan": 2}
    assert stats["latency_seconds"]["n"] == 2 and stats["latency_seconds"]["p95"] >= stats["latency_seconds"]["p50"] > 0
    assert stats["cost_usd"] == 0 and stats["tool_calls"] > 0


def test_stats_needs_a_key(client):
    assert client.get("/v1/stats").status_code == 401


def test_cost_follows_the_formula():
    assert estimate_cost(1_000_000, 500_000, 0.15, 0.6) == pytest.approx(0.45)
    assert estimate_cost(5_000, 900, 0, 0) == 0
    assert cost_formula(0.0, 0.0) == "(prompt_tokens * 0.0 + completion_tokens * 0.0) / 1000000"


@pytest.mark.parametrize(
    ("values", "pct", "expected"),
    [([], 50, None), ([7.0], 95, 7.0), ([1.0, 2.0, 3.0, 4.0], 50, 2.0), ([1.0, 2.0, 3.0, 4.0], 95, 4.0)],
)
def test_percentile_is_nearest_rank(values, pct, expected):
    assert percentile(values, pct) == expected
