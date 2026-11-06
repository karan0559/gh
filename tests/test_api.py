"""The web service end to end: auth, the approval flow, restart recovery, idempotency and the page's safety rules."""

from __future__ import annotations

import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.app import DEMO_KEYS, UI_DIR, Settings, create_app

QUESTION = "What was North net revenue in Q3 2026?"
SHARE_INSIDE = "Email the North Q3 2026 net revenue report to cfo@novaretail.example"
SHARE_OUTSIDE = "Email the North Q3 2026 net revenue report to partner@outside.example"
ANALYST = {"X-API-Key": DEMO_KEYS["analyst"]}
APPROVER = {"X-API-Key": DEMO_KEYS["approver"]}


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
def client(tmp_path, sales_db_path) -> TestClient:
    return make_client(tmp_path, sales_db_path)


def wait_for(client: TestClient, request_id: str, until: tuple[str, ...] = ("done", "error", "awaiting_approval")):
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        job = client.get(f"/api/requests/{request_id}", headers=ANALYST).json()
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
    return client.get("/mock/email/outbox").json()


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


def test_a_question_runs_to_a_validated_answer(client):
    job = ask(client, QUESTION)
    assert job["status"] == "done"
    response = job["result"]["response"]
    assert response["status"] == "answered"
    assert "₹167.63M" in response["summary"]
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


def test_a_share_request_pauses_for_approval_and_sends_nothing(client):
    job = ask(client, SHARE_INSIDE)
    assert job["status"] == "awaiting_approval"
    action = pending_action(job)
    assert action["approval_id"].startswith("a-")
    assert outbox(client) == []
    pending = client.get("/api/approvals?status=pending", headers=ANALYST).json()
    assert [item["approval_id"] for item in pending] == [action["approval_id"]]
    assert pending[0]["proposed_args"]["to"] == ["cfo@novaretail.example"]
    assert "₹167.63M" in pending[0]["proposed_args"]["body"]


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
    assert len(emails) == 1 and emails[0]["to"] == ["cfo@novaretail.example"]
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
    edited = {**approval["proposed_args"], "to": ["partner-desk@novaretail.example"]}
    assert decide(client, approval["approval_id"], {"action": "edit", "args": edited}).status_code == 200
    done = wait_for(client, job["request_id"], ("done", "error"))
    assert done["result"]["response"]["actions"][0]["status"] == "sent"
    assert outbox(client)[0]["to"] == ["partner-desk@novaretail.example"]


def test_edited_arguments_are_validated(client):
    approval_id = pending_action(ask(client, SHARE_INSIDE))["approval_id"]
    response = decide(
        client, approval_id, {"action": "edit", "args": {"to": ["not-an-email"], "subject": "x", "body": "y"}}
    )
    assert response.status_code == 422


def test_a_paused_approval_survives_a_restart(tmp_path, sales_db_path):
    """Kill the process while an approval is pending, start a new one on the same files, and approve there."""
    first = make_client(tmp_path, sales_db_path)
    job = ask(first, SHARE_INSIDE)
    approval_id = pending_action(job)["approval_id"]
    del first  # the old app, its worker and its connections are gone

    second = make_client(tmp_path, sales_db_path)
    assert second.get(f"/api/requests/{job['request_id']}", headers=ANALYST).json()["status"] == "awaiting_approval"
    assert decide(second, approval_id, {"action": "approve"}).status_code == 200
    done = wait_for(second, job["request_id"], ("done", "error"))
    assert done["result"]["response"]["actions"][0]["status"] == "sent"
    assert len(outbox(second)) == 1


def test_a_run_cut_off_by_a_restart_is_reported_not_lost(tmp_path, sales_db_path):
    from agent.store import AppStore

    store = AppStore(tmp_path / "app.db")
    store.create_request("r-cut", "q", "fixed_plan", "analyst")
    client = make_client(tmp_path, sales_db_path)
    job = client.get("/api/requests/r-cut", headers=ANALYST).json()
    assert (job["status"], job["error"]) == ("error", "Interrupted by a restart.")


def test_a_failing_mail_service_is_retried_then_reported(client):
    client.post("/mock/config", json={"fail_rate": 1.0, "latency_ms": 0})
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
