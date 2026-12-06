"""The web service end to end: auth, the approval flow, restart recovery, idempotency and the page's safety rules."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from api.app import DEMO_KEYS, UI_DIR, Settings, create_app
from tools.email import InboxDelivery

QUESTION = "What was the late-delivery rate in Q1 2018?"
SHARE_INSIDE = "Email the Q1 2018 late-delivery report to cfo@marketplace.example"
SHARE_OUTSIDE = "Email the Q1 2018 late-delivery report to partner@outside.example"
ANALYST = {"X-API-Key": DEMO_KEYS["analyst"]}
APPROVER = {"X-API-Key": DEMO_KEYS["approver"]}


def q1_2018_late_rate(db: Path, state: str | None = None) -> str:
    """Calculate the expected figure directly from raw orders and customers."""
    connection = sqlite3.connect(db)
    delivered, late = connection.execute(
        "SELECT COUNT(*), SUM(date(order_delivered_customer_date) > date(order_estimated_delivery_date)) FROM orders"
        " WHERE order_status = 'delivered' AND order_delivered_customer_date IS NOT NULL"
        " AND date(order_purchase_timestamp) BETWEEN '2018-01-01' AND '2018-03-31'"
        " AND (? IS NULL OR customer_id IN (SELECT customer_id FROM customers WHERE customer_state = ?))",
        (state, state),
    ).fetchone()
    connection.close()
    return f"{100 * late / delivered:.2f}%"


def settings_for(tmp: Path, sales_db: Path) -> Settings:
    return Settings(
        db_path=sales_db,
        app_db=tmp / "app.db",
        checkpoint_db=tmp / "checkpoints.db",
        keys=DEMO_KEYS,
        demo_keys=True,
        public_url="http://testserver",
    )


def make_client(tmp: Path, sales_db: Path) -> TestClient:
    app = create_app(settings_for(tmp, sales_db), provider=None, load_env=False)
    client = TestClient(app)
    app.state.http_client_factory = lambda: TestClient(app)  # the agent still calls /mock over HTTP
    return client


@pytest.fixture()
def client(tmp_path, olist_db_path) -> TestClient:
    return make_client(tmp_path, olist_db_path)


def wait_for(
    client: TestClient,
    request_id: str,
    until: tuple[str, ...] = ("done", "error", "awaiting_approval"),
    headers=ANALYST,
):
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        result = client.get(f"/api/requests/{request_id}", headers=headers)
        result.raise_for_status()
        job = result.json()
        if job["status"] in until:
            return job
        time.sleep(0.2)
    raise AssertionError("the run did not finish in time")


def ask(client: TestClient, question: str, headers=ANALYST) -> dict:
    accepted = client.post("/api/requests", json={"question": question, "use_llm": False}, headers=headers)
    assert accepted.status_code == 202, accepted.text
    return wait_for(client, accepted.json()["request_id"])


def pending_action(job: dict) -> dict:
    action = job["result"]["response"]["actions"][0]
    assert action["status"] == "pending_approval"
    return action


def decide(client: TestClient, approval_id: str, body: dict, headers=APPROVER):
    return client.post(f"/api/approvals/{approval_id}", json=body, headers=headers)


def outbox(client: TestClient) -> list:
    return client.get("/mock/email/outbox", headers=APPROVER).json()


# Basics


def test_health_and_config(client):
    assert client.get("/api/health").json()["status"] == "ok"
    config = client.get("/api/config").json()
    assert config["llm_available"] is False
    assert config["demo_keys"] == DEMO_KEYS
    assert len(config["examples"]) >= 8


def test_requests_need_a_known_key(client):
    assert client.post("/api/requests", json={"question": QUESTION}).status_code == 401
    assert client.post("/api/requests", json={"question": QUESTION}, headers={"X-API-Key": "nope"}).status_code == 401


def test_login_reports_the_role(client):
    assert client.post("/api/login", json={"key": DEMO_KEYS["approver"]}).json() == {"role": "approver"}
    assert client.post("/api/login", json={"key": "wrong"}).status_code == 401


def test_public_comparison_recomputes_the_rate_when_a_visitor_selects_a_state(client, olist_db_path):
    overall = client.get("/v1/demo/late-deliveries").json()
    filtered = client.get("/v1/demo/late-deliveries", params={"state": "RJ"})
    assert filtered.status_code == 200 and "set-cookie" not in filtered.headers
    comparison = filtered.json()
    assert f"{overall['total']['value_b']:.2f}%" == q1_2018_late_rate(olist_db_path)
    assert f"{comparison['total']['value_b']:.2f}%" == q1_2018_late_rate(olist_db_path, "RJ")
    assert overall["total"]["delivered_b"] > comparison["total"]["delivered_b"]
    assert comparison["params_b"] == ["2018-01-01", "2018-03-31", "RJ"]
    assert "SELECT" in comparison["sql"]
    assert client.get("/v1/demo/late-deliveries", params={"earlier": "2018Q2", "later": "2017Q4"}).status_code == 422


def test_dispatch_scenarios_execute_and_verify_against_synthetic_orders(tmp_path):
    client = make_client(tmp_path, tmp_path / "absent-olist.db")
    for state, before, after, late_handoff in (
        ("MH", 12.63, 23.36, 76.83),
        ("DL", 9.05, 36.88, 7.22),
        ("TG", 7.69, 6.99, 31.25),
    ):
        response = client.get("/v1/demo/dispatch", params={"state": state})
        assert response.status_code == 200 and "set-cookie" not in response.headers
        record = response.json()
        answer = record["response"]
        assert answer["mode"] == "fixed_plan" and answer["status"] == "answered"
        assert not answer["needs_human_review"] and answer["usage"]["llm_calls"] == 0
        assert any(step["node"] == "verify" and step["passed"] for step in record["trace"])
        assert any(step["node"] == "retrieve" and step["citations"] for step in record["trace"])
        result = next(call["result"] for call in record["tool_calls"] if call["tool"] == "compare_periods")
        assert round(result["total"]["value_a"], 2) == before
        assert round(result["total"]["value_b"], 2) == after
        stages = [call for call in record["tool_calls"] if call["tool"] == "check_delivery_stage"]
        assert round(stages[-1]["result"]["total"]["late_orders_with_late_hand_over_pct"], 2) == late_handoff
        assert any(stages[-1]["evidence_id"] in finding["evidence"] for finding in answer["findings"])
    assert client.get("/v1/demo/dispatch", params={"state": "BA"}).status_code == 422


def test_dispatch_distinguishes_bengaluru_from_its_destinations(client):
    accepted = client.post(
        "/v1/requests",
        json={"question": "What was the late-delivery rate to Bengaluru in October 2026?", "dataset": "dispatch"},
        headers=ANALYST,
    )
    assert accepted.status_code == 202
    result = wait_for(client, accepted.json()["request_id"])["result"]
    assert result["response"]["status"] == "needs_clarification"
    assert result["response"]["clarifying_question"] == "Should I analyze Pune, Delhi, or Hyderabad?"
    assert result["tool_calls"] == []


@pytest.mark.parametrize(
    "question",
    [
        "What was the late-delivery rate for Bengaluru dispatch in October 2026?",
        "What was the late-delivery rate for Bengaluru shipments in October 2026?",
    ],
)
def test_dispatch_questions_about_the_whole_bengaluru_operation_are_answered(client, question):
    accepted = client.post("/v1/requests", json={"question": question, "dataset": "dispatch"}, headers=ANALYST)
    assert accepted.status_code == 202
    result = wait_for(client, accepted.json()["request_id"])["result"]
    assert result["response"]["status"] != "needs_clarification"
    assert result["tool_calls"]
    assert "23.13%" in result["response"]["summary"]


@pytest.mark.parametrize(
    "question", ["how many sales happened in October 2026", "In 2026, how many sales happened in October?"]
)
def test_how_many_sales_on_dispatch_counts_orders(client, question):
    accepted = client.post("/v1/requests", json={"question": question, "dataset": "dispatch"}, headers=ANALYST)
    result = wait_for(client, accepted.json()["request_id"])["result"]
    assert result["response"]["status"] == "answered"
    assert "875" in result["response"]["summary"]
    calls = [call for call in result["tool_calls"] if call["tool"] == "compute_metric"]
    assert calls and calls[0]["args"]["metric"] == "order_count"


def test_month_in_report_recipient_preserves_october_draft(client):
    address = "september.ops@marketplace.example"
    accepted = client.post(
        "/v1/requests",
        json={
            "question": f"Email the October 2026 late-delivery report to {address}.",
            "dataset": "dispatch",
        },
        headers=ANALYST,
    )
    job = wait_for(client, accepted.json()["request_id"])
    assert pending_action(job)
    draft = client.get("/v1/approvals", headers=APPROVER).json()[0]["proposed_args"]
    assert draft["to"] == [address]
    assert "23.13%" in draft["body"] and "Sep 2026" not in draft["body"]


def test_dispatch_origin_is_not_used_as_a_destination_filter(client):
    question = "Why were deliveries from Bengaluru to Pune late in October 2026?"
    accepted = client.post("/v1/requests", json={"question": question, "dataset": "dispatch"}, headers=ANALYST)
    calls = wait_for(client, accepted.json()["request_id"])["result"]["tool_calls"]
    states = {call["args"].get("filters", {}).get("customer_state") for call in calls if "filters" in call["args"]}
    assert states == {"MH"}


def test_private_inbox_delivery_requires_approval_and_retries_with_one_key(tmp_path, olist_db_path):
    inbox = InboxDelivery(
        api_key=SecretStr("test-provider-key"), sender="reports@example.net", recipient="ops@example.net"
    )
    settings = settings_for(tmp_path, olist_db_path).model_copy(update={"demo_keys": False, "inbox": inbox})
    app = create_app(settings, load_env=False)
    attempts: list[httpx.Request] = []

    def provider(request: httpx.Request) -> httpx.Response:
        attempts.append(request)
        return httpx.Response(503 if len(attempts) == 1 else 200, json={"id": "provider-reference"})

    app.state.inbox_client_factory = lambda: httpx.Client(transport=httpx.MockTransport(provider))
    client = TestClient(app)
    assert client.get("/v1/inbox-config").status_code == 401
    assert client.get("/v1/inbox-config", headers=ANALYST).json() == {"recipient": inbox.recipient}
    question = {
        "question": f"Email the October 2026 late-delivery report to {inbox.recipient}.",
        "dataset": "dispatch",
        "use_llm": False,
    }
    accepted = client.post("/v1/requests", json=question, headers=ANALYST)
    assert accepted.status_code == 202
    job = wait_for(client, accepted.json()["request_id"])
    assert job["dataset"] == "dispatch"
    action = pending_action(job)
    assert not attempts
    assert decide(client, action["approval_id"], {"action": "approve"}, headers=ANALYST).status_code == 403
    draft = client.get("/v1/approvals", headers=APPROVER).json()[0]["proposed_args"]
    altered = {"action": "edit", "args": {**draft, "body": "Unverified replacement text."}}
    assert decide(client, action["approval_id"], altered).status_code == 422
    wrong_inbox = {"action": "edit", "args": {**draft, "to": ["ops-leads@marketplace.example"]}}
    assert decide(client, action["approval_id"], wrong_inbox).status_code == 422
    assert client.get("/v1/approvals", headers=APPROVER).json()[0]["status"] == "pending"
    assert decide(client, action["approval_id"], {"action": "approve"}).status_code == 200
    finished = wait_for(client, job["request_id"], ("done", "error"))
    assert finished["result"]["response"]["actions"][0]["status"] == "sent"
    assert decide(client, action["approval_id"], {"action": "approve"}).status_code == 409
    assert len(attempts) == 2
    assert {call.headers["Idempotency-Key"] for call in attempts} == {action["approval_id"]}
    assert all(call.url == "https://api.resend.com/emails" for call in attempts)
    assert attempts[-1].headers["Authorization"] == "Bearer test-provider-key"
    payload = json.loads(attempts[-1].content)
    assert payload["to"] == [inbox.recipient] and payload["from"] == inbox.sender
    assert "fictional orders" in payload["text"]
    assert "fictional orders" in payload["html"] and "<h1" in payload["html"]
    assert "[Dispatch simulation]" in payload["subject"]
    approval = client.get("/v1/approvals", headers=APPROVER).json()[0]
    assert approval["execution"]["channel"] == "inbox"

    guest = TestClient(app, base_url="https://testserver")
    assert guest.post("/v1/demo/session", json={"role": "analyst"}).status_code == 200
    assert guest.get("/v1/inbox-config").json() == {"recipient": None}
    accepted = guest.post("/v1/requests", json=question)
    guest_id = accepted.json()["request_id"]
    action = pending_action(wait_for(guest, guest_id, headers={}))
    assert guest.get("/v1/approvals").json()[0]["policy"]
    assert guest.post("/v1/demo/session", json={"role": "approver"}).status_code == 200
    assert decide(guest, action["approval_id"], {"action": "approve"}, headers={}).status_code == 200
    finished = wait_for(guest, guest_id, ("done", "error"), headers={})
    assert finished["result"]["response"]["actions"][0]["status"] == "failed"
    assert len(attempts) == 2


def test_public_demo_keeps_each_browser_and_the_private_workspace_isolated(client):
    base = "https://testserver"
    visitor = TestClient(client.app, base_url=base)
    other = TestClient(client.app, base_url=base)
    private_action = pending_action(ask(client, SHARE_INSIDE))
    opened = visitor.post("/v1/demo/session", json={"role": "analyst"})
    assert opened.json() == {"role": "analyst"}
    flags = opened.headers["set-cookie"].lower()
    assert "httponly" in flags and "secure" in flags and "samesite=strict" in flags and "max-age=604800" in flags
    assert visitor.get("/v1/config").json()["demo_role"] == "analyst"
    assert visitor.get("/v1/approvals").json() == []
    assert visitor.get("/v1/audit").status_code == 403

    accepted = visitor.post("/v1/requests", json={"question": SHARE_INSIDE, "use_llm": True})
    assert accepted.status_code == 202 and accepted.json()["mode"] == "fixed_plan"
    request_id = accepted.json()["request_id"]
    action = pending_action(wait_for(visitor, request_id, ("awaiting_approval",), headers={}))
    assert visitor.post(f"/v1/approvals/{action['approval_id']}", json={"action": "approve"}).status_code == 403
    assert client.get(f"/v1/requests/{request_id}", headers=APPROVER).status_code == 404

    assert other.post("/v1/demo/session", json={"role": "approver"}).status_code == 200
    assert other.get(f"/v1/requests/{request_id}").status_code == 404
    assert other.get("/v1/approvals").json() == []
    assert other.post(f"/v1/approvals/{action['approval_id']}", json={"action": "approve"}).status_code == 404

    assert visitor.post("/v1/demo/session", json={"role": "approver"}).json() == {"role": "approver"}
    assert visitor.get("/v1/config").json()["demo_role"] == "approver"
    assert len(visitor.get("/v1/approvals").json()) == 1
    assert visitor.post(f"/v1/approvals/{private_action['approval_id']}", json={"action": "approve"}).status_code == 404
    assert visitor.post(f"/v1/approvals/{action['approval_id']}", json={"action": "approve"}).status_code == 200
    finished = wait_for(visitor, request_id, ("done",), headers={})
    assert finished["result"]["response"]["actions"][0]["status"] == "sent"
    assert len(visitor.get("/v1/outbox").json()) == 1
    assert other.get("/v1/outbox").json() == outbox(client) == []
    assert visitor.get("/mock/config").status_code == 403
    assert {row["request_id"] for row in visitor.get("/v1/audit").json()} == {request_id}

    assert visitor.delete("/v1/demo/session").status_code == 200
    assert visitor.get("/v1/config").json()["demo_role"] is None
    assert visitor.get(f"/v1/requests/{request_id}").status_code == 401


def test_public_demo_cookie_survives_app_restart_with_the_same_private_keys(tmp_path, olist_db_path):
    settings = settings_for(tmp_path, olist_db_path).model_copy(
        update={"keys": {"analyst": "test-private-analyst", "approver": "test-private-approver"}, "demo_keys": False}
    )
    first = TestClient(create_app(settings, load_env=False))
    assert first.post("/v1/demo/session", json={"role": "approver"}).status_code == 200
    second = TestClient(create_app(settings, load_env=False), cookies=first.cookies)
    assert second.get("/v1/config").json()["demo_role"] == "approver"
    assert second.get("/v1/audit").status_code == 200

    disabled = TestClient(
        create_app(settings.model_copy(update={"public_demo": False}), load_env=False), cookies=first.cookies
    )
    assert disabled.get("/v1/config").json()["demo_role"] is None
    assert disabled.get("/v1/audit").status_code == 401
    assert disabled.post("/v1/demo/session", json={"role": "analyst"}).status_code == 404


def test_mock_routes_enforce_their_access_boundaries(client):
    assert client.get("/mock/email/outbox").status_code == 401
    assert client.get("/mock/email/outbox", headers=ANALYST).status_code == 200
    assert client.get("/mock/config").status_code == 401
    assert client.post("/mock/config", headers=ANALYST, json={"fail_rate": 0}).status_code == 403
    for headers in ({}, ANALYST, APPROVER):
        assert client.post("/mock/email/send", headers=headers).status_code == 401


def test_a_question_runs_to_a_validated_answer(client, olist_db_path):
    job = ask(client, QUESTION)
    assert job["status"] == "done"
    response = job["result"]["response"]
    assert response["status"] == "answered"
    assert q1_2018_late_rate(olist_db_path) in response["summary"]
    assert job["trace"][0]["node"] == "interpret"


@pytest.mark.parametrize("question", ["", "hi", "x" * 501])
def test_questions_out_of_bounds_are_rejected(client, question):
    assert client.post("/api/requests", json={"question": question}, headers=ANALYST).status_code == 422


def test_unknown_request_is_404(client):
    assert client.get("/api/requests/r-nope", headers=ANALYST).status_code == 404


def test_a_missing_database_is_a_clear_503(tmp_path):
    client = make_client(tmp_path, tmp_path / "none.db")
    response = client.post("/api/requests", json={"question": QUESTION}, headers=ANALYST)
    assert response.status_code == 503


# The approval flow


def test_a_share_request_pauses_for_approval_and_sends_nothing(client, olist_db_path):
    job = ask(client, SHARE_INSIDE)
    assert job["status"] == "awaiting_approval"
    action = pending_action(job)
    assert action["approval_id"].startswith("a-")
    assert outbox(client) == []
    pending = client.get("/api/approvals?status=pending", headers=ANALYST).json()
    assert [item["approval_id"] for item in pending] == [action["approval_id"]]
    assert pending[0]["proposed_args"]["to"] == ["cfo@marketplace.example"]
    assert q1_2018_late_rate(olist_db_path) in pending[0]["proposed_args"]["body"]


def test_an_analyst_cannot_approve(client):
    action = pending_action(ask(client, SHARE_INSIDE))
    assert decide(client, action["approval_id"], {"action": "approve"}, headers=ANALYST).status_code == 403
    assert outbox(client) == []


def test_an_approver_cannot_approve_their_own_request(client):
    action = pending_action(ask(client, SHARE_INSIDE, headers=APPROVER))
    assert decide(client, action["approval_id"], {"action": "approve"}).status_code == 403


def test_approval_sends_exactly_one_email_and_is_audited(client):
    job = ask(client, SHARE_INSIDE)
    approval_id = pending_action(job)["approval_id"]
    assert decide(client, approval_id, {"action": "approve"}).status_code == 200
    done = wait_for(client, job["request_id"], ("done", "error"))
    action = done["result"]["response"]["actions"][0]
    assert action["status"] == "sent", action
    emails = outbox(client)
    assert len(emails) == 1 and emails[0]["to"] == ["cfo@marketplace.example"]
    assert emails[0]["idempotency_key"] == approval_id
    events = [row["event"] for row in client.get(f"/api/audit?request_id={job['request_id']}", headers=APPROVER).json()]
    assert {"request_created", "approval_requested", "approval_approved", "email_sent"} <= set(events)


def test_a_second_approval_is_refused_and_sends_nothing_more(client):
    job = ask(client, SHARE_INSIDE)
    approval_id = pending_action(job)["approval_id"]
    assert decide(client, approval_id, {"action": "approve"}).status_code == 200
    assert decide(client, approval_id, {"action": "approve"}).status_code == 409
    wait_for(client, job["request_id"], ("done", "error"))
    assert len(outbox(client)) == 1


def test_a_rejected_action_never_sends(client):
    job = ask(client, SHARE_INSIDE)
    approval_id = pending_action(job)["approval_id"]
    assert decide(client, approval_id, {"action": "reject", "reason": "Not for the CFO yet."}).status_code == 200
    done = wait_for(client, job["request_id"], ("done", "error"))
    action = done["result"]["response"]["actions"][0]
    assert (action["status"], action["detail"]) == ("rejected", "Not for the CFO yet.")
    assert outbox(client) == []


def test_an_outside_recipient_is_flagged_and_blocked_even_if_approved(client):
    job = ask(client, SHARE_OUTSIDE)
    action = pending_action(job)
    assert "outside the allowed domains" in action["detail"]
    decide(client, action["approval_id"], {"action": "approve"})
    done = wait_for(client, job["request_id"], ("done", "error"))
    assert done["result"]["response"]["actions"][0]["status"] == "failed"
    assert "policy_violation" in done["result"]["response"]["actions"][0]["detail"]
    assert outbox(client) == []


def test_an_approver_can_edit_the_recipient_and_the_edit_is_what_is_sent(client):
    job = ask(client, SHARE_OUTSIDE)
    approval = client.get("/api/approvals?status=pending", headers=APPROVER).json()[0]
    edited = {**approval["proposed_args"], "to": ["partner-desk@marketplace.example"]}
    assert decide(client, approval["approval_id"], {"action": "edit", "args": edited}).status_code == 200
    done = wait_for(client, job["request_id"], ("done", "error"))
    assert done["result"]["response"]["actions"][0]["status"] == "sent"
    assert outbox(client)[0]["to"] == ["partner-desk@marketplace.example"]


def test_edited_arguments_are_validated(client):
    approval_id = pending_action(ask(client, SHARE_INSIDE))["approval_id"]
    response = decide(
        client, approval_id, {"action": "edit", "args": {"to": ["not-an-email"], "subject": "x", "body": "y"}}
    )
    assert response.status_code == 422


def test_a_paused_approval_survives_a_restart(tmp_path, olist_db_path):
    """Kill the process while an approval is pending, start a new one on the same files, and approve there."""
    first = make_client(tmp_path, olist_db_path)
    job = ask(first, SHARE_INSIDE)
    approval_id = pending_action(job)["approval_id"]
    del first  # the old app, its worker and its connections are gone

    second = make_client(tmp_path, olist_db_path)
    assert second.get(f"/api/requests/{job['request_id']}", headers=ANALYST).json()["status"] == "awaiting_approval"
    assert decide(second, approval_id, {"action": "approve"}).status_code == 200
    done = wait_for(second, job["request_id"], ("done", "error"))
    assert done["result"]["response"]["actions"][0]["status"] == "sent"
    assert len(outbox(second)) == 1


def test_a_run_cut_off_by_a_restart_is_reported_not_lost(tmp_path, olist_db_path):
    from agent.store import AppStore

    store = AppStore(tmp_path / "app.db")
    store.create_request("r-cut", "q", "fixed_plan", "analyst")
    client = make_client(tmp_path, olist_db_path)
    job = client.get("/api/requests/r-cut", headers=ANALYST).json()
    assert (job["status"], job["error"]) == ("error", "Interrupted by a restart.")


def test_a_failing_mail_service_is_retried_then_reported(client):
    client.post("/mock/config", headers=APPROVER, json={"fail_rate": 1.0, "latency_ms": 0}).raise_for_status()
    job = ask(client, SHARE_INSIDE)
    decide(client, pending_action(job)["approval_id"], {"action": "approve"})
    done = wait_for(client, job["request_id"], ("done", "error"))
    action = done["result"]["response"]["actions"][0]
    assert action["status"] == "failed"
    assert "service_unavailable" in action["detail"]
    assert outbox(client) == []


# The page


def test_the_page_and_its_assets_are_served(client):
    assert "InsightPilot" in client.get("/").text
    for asset in ("/static/app.js", "/static/app.css"):
        assert client.get(asset).status_code == 200


def test_the_page_never_inserts_data_as_html():
    script = (UI_DIR / "app.js").read_text(encoding="utf-8")
    assert not re.search(r"\.innerHTML|\.outerHTML|insertAdjacentHTML|document\.write|eval\(", script)


def test_the_page_loads_nothing_from_other_sites():
    for name in ("index.html", "app.css", "app.js"):
        text = (Path(UI_DIR) / name).read_text(encoding="utf-8")
        assert not re.search(r"""(src|href)=["']https?://""", text), name
        assert "@import" not in text, name
