"""A slow LLM run must not hold up no-LLM questions or approvals, and a queued question says it is waiting."""

from __future__ import annotations

import threading

from fastapi.testclient import TestClient
from pydantic import SecretStr

from agent.llm import LLMError
from api.app import UI_DIR, create_app
from tests.test_api import ANALYST, APPROVER, SHARE_INSIDE, outbox, settings_for, wait_for

EVALUATOR_KEY = "test-only-evaluator-credential-that-is-long-enough"
EVALUATOR = {"X-API-Key": EVALUATOR_KEY}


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


def submit(client: TestClient, question: str, use_llm: bool, headers=ANALYST) -> str:
    accepted = client.post("/v1/requests", json={"question": question, "use_llm": use_llm}, headers=headers)
    assert accepted.status_code == 202, accepted.text
    return accepted.json()["request_id"]


def test_fixed_plan_runs_and_approvals_do_not_wait_behind_an_llm_run(tmp_path, olist_db_path):
    provider = BlockingProvider()
    settings = settings_for(tmp_path, olist_db_path).model_copy(
        update={"evaluator_enabled": True, "evaluator_key": SecretStr(EVALUATOR_KEY)}
    )
    app = create_app(settings, provider=provider, load_env=False)
    client = TestClient(app)
    app.state.http_client_factory = lambda: TestClient(app)
    try:
        slow = submit(client, "Why did the late-delivery rate rise in Q1 2018?", use_llm=True, headers=EVALUATOR)
        assert provider.started.wait(30), "the LLM run never started"
        queued = submit(
            client, "Why are deliveries to RJ late so much more often than deliveries to MG?", True, EVALUATOR
        )
        assert client.get(f"/v1/requests/{queued}", headers=EVALUATOR).json()["queue_position"] == 1
        assert client.get(f"/v1/requests/{slow}", headers=EVALUATOR).json()["queue_position"] == 0

        # While the LLM run is stuck, a no-LLM question answers and an approval sends its email.
        quick = wait_for(client, submit(client, "What was the late-delivery rate in Q1 2018?", use_llm=False))
        assert quick["status"] == "done"
        share = wait_for(client, submit(client, SHARE_INSIDE, use_llm=False))
        approval_id = share["result"]["response"]["actions"][0]["approval_id"]
        decided = client.post(f"/v1/approvals/{approval_id}", json={"action": "approve"}, headers=APPROVER)
        assert decided.status_code == 200
        assert wait_for(client, share["request_id"], until=("done", "error"))["status"] == "done"
        assert len(outbox(client)) == 1
        assert client.get(f"/v1/requests/{slow}", headers=EVALUATOR).json()["status"] == "running"
    finally:
        provider.release.set()
    # Released, both LLM runs fall back to the fixed plan and finish.
    for request_id in (slow, queued):
        assert wait_for(client, request_id, headers=EVALUATOR)["status"] == "done"


def test_evaluator_is_opt_in_scoped_and_capped(tmp_path, olist_db_path):
    settings = settings_for(tmp_path, olist_db_path).model_copy(
        update={"evaluator_key": SecretStr(EVALUATOR_KEY), "evaluator_request_cap": 2}
    )
    provider = BlockingProvider()
    provider.release.set()
    disabled = TestClient(create_app(settings, provider=provider, load_env=False))
    assert disabled.get("/v1/config").json()["llm_available"] is False
    assert disabled.post("/v1/login", json={"key": EVALUATOR_KEY}).status_code == 401
    settings = settings.model_copy(update={"evaluator_enabled": True})
    client = TestClient(create_app(settings, provider=provider, load_env=False))
    assert client.post("/v1/login", json={"key": EVALUATOR_KEY}).json() == {"role": "analyst", "evaluator": True}
    question = {"question": "What was the late-delivery rate in Q1 2018?"}
    fixed = client.post("/v1/requests", json=question, headers=EVALUATOR).json()
    assert fixed["mode"] == "fixed_plan"
    model = client.post("/v1/requests", json={**question, "use_llm": True}, headers=EVALUATOR).json()
    assert model["mode"] == "llm"
    assert provider.started.wait(5)
    assert client.post("/v1/requests", json=question, headers=EVALUATOR).status_code == 429
    assert client.get(f"/v1/requests/{model['request_id']}", headers=ANALYST).status_code == 404
    private = client.post("/v1/requests", json={**question, "use_llm": True}, headers=ANALYST).json()
    assert private["mode"] == "fixed_plan"
    assert client.get(f"/v1/requests/{private['request_id']}", headers=EVALUATOR).status_code == 404
    assert client.get("/v1/inbox-config", headers=EVALUATOR).json() == {"recipient": None}
    assert client.post("/v1/demo/session", json={"role": "analyst"}).status_code == 200
    assert client.post("/v1/requests", json={**question, "use_llm": True}).json()["mode"] == "fixed_plan"
    for request in (fixed, model):
        assert wait_for(client, request["request_id"], headers=EVALUATOR)["status"] == "done"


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
