"""C5: the /v1 prefix, per-key rate limits, the body size limit and the same-origin rule."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from api.app import UI_DIR, create_app
from api.ratelimit import RateLimiter
from tests.test_api import ANALYST, APPROVER, QUESTION, settings_for, wait_for


def client_with(tmp_path, db_path, **overrides) -> TestClient:
    settings = settings_for(tmp_path, db_path).model_copy(update=overrides)
    app = create_app(settings, provider=None, load_env=False)
    app.state.http_client_factory = lambda: TestClient(app)
    return TestClient(app)


@pytest.fixture()
def client(tmp_path, olist_db_path):
    return client_with(tmp_path, olist_db_path)


# The prefix


def test_v1_and_the_older_alias_both_answer(client):
    assert client.get("/v1/config").json() == client.get("/api/config").json()


def test_failed_key_attempts_share_one_limit_and_valid_keys_still_work(client):
    for _ in range(6):
        assert client.post("/v1/login", json={"key": "incorrect"}).status_code == 401
        assert client.get("/api/datasets", headers={"X-API-Key": "incorrect"}).status_code == 401
    refused = client.post("/api/login", json={"key": "incorrect"})
    assert refused.status_code == 429 and 1 <= int(refused.headers["retry-after"]) <= 60
    assert client.get("/v1/datasets", headers=ANALYST).status_code == 200


def test_the_page_calls_only_v1():
    script = (UI_DIR / "app.js").read_text(encoding="utf-8")
    assert "/v1/requests" in script and "/api/" not in script


def test_the_openapi_schema_lists_v1_only(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert "/v1/requests" in paths and not any(path.startswith("/api/") for path in paths)


# Rate limits


def test_the_fourth_call_over_a_limit_of_three_gets_429(tmp_path, olist_db_path):
    client = client_with(tmp_path, olist_db_path, rate_limit_per_minute=3)
    assert [client.get("/v1/approvals", headers=ANALYST).status_code for _ in range(3)] == [200, 200, 200]
    refused = client.get("/v1/approvals", headers=ANALYST)
    assert refused.status_code == 429
    assert 1 <= int(refused.headers["retry-after"]) <= 60


def test_each_key_has_its_own_limit(tmp_path, olist_db_path):
    client = client_with(tmp_path, olist_db_path, rate_limit_per_minute=1)
    assert client.get("/v1/approvals", headers=ANALYST).status_code == 200
    assert client.get("/v1/approvals", headers=ANALYST).status_code == 429
    assert client.get("/v1/approvals", headers=APPROVER).status_code == 200


def test_new_runs_have_a_tighter_limit(tmp_path, olist_db_path):
    client = client_with(tmp_path, olist_db_path, run_limit_per_minute=1)
    body = {"question": QUESTION, "use_llm": False}
    first = client.post("/v1/requests", json=body, headers=ANALYST)
    assert first.status_code == 202
    assert client.post("/v1/requests", json=body, headers=ANALYST).status_code == 429
    assert client.get("/v1/approvals", headers=ANALYST).status_code == 200  # polling is not a new run
    wait_for(client, first.json()["request_id"])


def test_health_is_not_rate_limited(tmp_path, olist_db_path):
    client = client_with(tmp_path, olist_db_path, rate_limit_per_minute=1)
    assert {client.get("/health").status_code for _ in range(5)} == {200}


def test_the_window_slides():
    now = [0.0]
    limiter = RateLimiter(clock=lambda: now[0])
    limiter.check("k", 1)
    with pytest.raises(HTTPException) as refused:
        limiter.check("k", 1)
    assert refused.value.status_code == 429
    now[0] = 60.0
    limiter.check("k", 1)


# Body size


def test_a_declared_oversized_body_gets_413(tmp_path, olist_db_path):
    client = client_with(tmp_path, olist_db_path, max_body_bytes=100)
    response = client.post("/v1/login", content=b"x" * 101, headers={"Content-Type": "application/json"})
    assert response.status_code == 413


def test_an_oversized_chunked_body_gets_413(tmp_path, olist_db_path):
    client = client_with(tmp_path, olist_db_path, max_body_bytes=100)

    def chunks():
        for _ in range(5):
            yield b"x" * 50

    response = client.post("/v1/login", content=chunks(), headers={"Content-Type": "application/json"})
    assert "content-length" not in response.request.headers
    assert response.status_code == 413


def test_a_body_at_the_limit_is_accepted(tmp_path, olist_db_path):
    client = client_with(tmp_path, olist_db_path, max_body_bytes=200)
    assert client.post("/v1/login", json={"key": "analyst-demo"}).status_code == 200


# Origins


def test_a_cross_origin_request_is_blocked(client):
    response = client.get("/v1/config", headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    assert "access-control-allow-origin" not in response.headers


def test_a_cross_origin_preflight_is_blocked(client):
    headers = {"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"}
    response = client.options("/v1/requests", headers=headers)
    assert response.status_code == 403
    assert "access-control-allow-origin" not in response.headers


def test_a_same_origin_post_is_allowed(client):
    headers = {"Origin": "http://testserver"}
    assert client.post("/v1/login", json={"key": "analyst-demo"}, headers=headers).status_code == 200


def test_a_request_without_an_origin_is_allowed(client):
    assert client.get("/v1/config").status_code == 200


def test_an_explicitly_allowed_origin_passes(tmp_path, olist_db_path):
    client = client_with(tmp_path, olist_db_path, allowed_origins=["https://partner.example"])
    assert client.get("/v1/config", headers={"Origin": "https://partner.example"}).status_code == 200
    assert client.get("/v1/config", headers={"Origin": "https://evil.example"}).status_code == 403
