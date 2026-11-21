"""A slow LLM run must not hold up no-LLM questions or approvals, and a queued question says it is waiting."""

from __future__ import annotations

import threading

from fastapi.testclient import TestClient

from agent.llm import LLMError
from api.app import UI_DIR, create_app
from tests.test_api import ANALYST, APPROVER, SHARE_INSIDE, outbox, settings_for, wait_for


class BlockingProvider:
    """Stands in for a free-tier LLM that takes minutes: every call waits until the test releases it."""

    name = "blocking"

    def __init__(self) -> None:
        self.release = threading.Event()
        self.started = threading.Event()

    def model_for(self, tier: str) -> str:
        return "test/blocking-model"

    def complete(self, messages, tier, max_tokens):
        self.started.set()
        self.release.wait(60)
        raise LLMError("released by the test")


def submit(client: TestClient, question: str, use_llm: bool) -> str:
    accepted = client.post("/v1/requests", json={"question": question, "use_llm": use_llm}, headers=ANALYST)
    assert accepted.status_code == 202, accepted.text
    return accepted.json()["request_id"]


def test_fixed_plan_runs_and_approvals_do_not_wait_behind_an_llm_run(tmp_path, olist_db_path):
    provider = BlockingProvider()
    app = create_app(settings_for(tmp_path, olist_db_path), provider=provider, load_env=False)
    client = TestClient(app)
    app.state.http_client_factory = lambda: TestClient(app)
    try:
        slow = submit(client, "Why did the late-delivery rate rise in Q1 2018?", use_llm=True)
        assert provider.started.wait(30), "the LLM run never started"
        queued = submit(client, "Why are deliveries to RJ late so much more often than deliveries to MG?", use_llm=True)
        assert client.get(f"/v1/requests/{queued}", headers=ANALYST).json()["queue_position"] == 1
        assert client.get(f"/v1/requests/{slow}", headers=ANALYST).json()["queue_position"] == 0

        # While the LLM run is stuck, a no-LLM question answers and an approval sends its email.
        quick = wait_for(client, submit(client, "What was the late-delivery rate in Q1 2018?", use_llm=False))
        assert quick["status"] == "done"
        share = wait_for(client, submit(client, SHARE_INSIDE, use_llm=False))
        approval_id = share["result"]["response"]["actions"][0]["approval_id"]
        decided = client.post(f"/v1/approvals/{approval_id}", json={"action": "approve"}, headers=APPROVER)
        assert decided.status_code == 200
        assert wait_for(client, share["request_id"], until=("done", "error"))["status"] == "done"
        assert len(outbox(client)) == 1
        assert client.get(f"/v1/requests/{slow}", headers=ANALYST).json()["status"] == "running"
    finally:
        provider.release.set()
    # Released, both LLM runs fall back to the fixed plan and finish.
    for request_id in (slow, queued):
        assert wait_for(client, request_id)["status"] == "done"


def test_a_finished_run_reports_no_queue(tmp_path, olist_db_path):
    app = create_app(settings_for(tmp_path, olist_db_path), provider=None, load_env=False)
    client = TestClient(app)
    job = wait_for(client, submit(client, "What is net revenue?", use_llm=False))
    assert job["queue_position"] == 0


def test_the_queue_message_and_key_handling_are_in_the_page():
    script = (UI_DIR / "app.js").read_text(encoding="utf-8")
    assert "job.queue_position > 0" in script
    # A typed key is checked with /v1/login before it is saved, and a rejected key is forgotten.
    assert script.index("await login(key)") < script.index('sessionStorage.setItem("insightpilot-key", key)')
    assert "forgetKey();" in script
