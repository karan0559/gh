"""The web service: health, config, a full question through the API, and the page's safety rules."""

from __future__ import annotations

import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.app import UI_DIR, create_app

QUESTION = "What was North net revenue in Q3 2026?"


@pytest.fixture(scope="module")
def client(sales_db_path) -> TestClient:
    return TestClient(create_app(db_path=sales_db_path, provider=None, load_env=False))


def wait_for(client: TestClient, request_id: str, timeout: float = 120.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/api/requests/{request_id}").json()
        if job["status"] != "running":
            return job
        time.sleep(0.2)
    raise AssertionError("the run did not finish in time")


def test_health_reports_the_database(client):
    assert client.get("/api/health").json() == {"status": "ok", "database": True}


def test_config_says_no_llm_and_lists_examples(client):
    config = client.get("/api/config").json()
    assert config["llm_available"] is False
    assert config["data_range"] == {"start": "2024-10-01", "end": "2026-09-30"}
    assert len(config["examples"]) >= 6


def test_a_question_runs_to_a_validated_answer(client):
    accepted = client.post("/api/requests", json={"question": QUESTION, "use_llm": True})
    assert accepted.status_code == 202
    assert accepted.json()["mode"] == "fixed_plan"
    job = wait_for(client, accepted.json()["request_id"])
    assert job["status"] == "done"
    response = job["result"]["response"]
    assert response["status"] == "answered"
    assert "₹167.63M" in response["summary"]
    assert job["trace"][0]["node"] == "interpret"
    assert job["trace"][-1]["node"] == "respond"
    assert job["result"]["tool_calls"]


def test_unknown_request_is_404(client):
    assert client.get("/api/requests/r-nope").status_code == 404


@pytest.mark.parametrize("question", ["", "hi", "x" * 501])
def test_questions_out_of_bounds_are_rejected(client, question):
    assert client.post("/api/requests", json={"question": question}).status_code == 422


def test_a_missing_database_is_a_clear_503(tmp_path):
    client = TestClient(create_app(db_path=tmp_path / "none.db", provider=None, load_env=False))
    response = client.post("/api/requests", json={"question": QUESTION})
    assert response.status_code == 503
    assert "python -m data.generate" in response.json()["detail"]


def test_the_page_and_its_assets_are_served(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "InsightPilot" in page.text
    for asset in ("/static/app.js", "/static/app.css"):
        assert client.get(asset).status_code == 200


def test_the_page_never_inserts_data_as_html():
    """Tool results are untrusted. The script must build the page with textContent only."""
    script = (UI_DIR / "app.js").read_text(encoding="utf-8")
    assert not re.search(r"\.innerHTML|\.outerHTML|insertAdjacentHTML|document\.write|eval\(", script)


def test_the_page_loads_nothing_from_other_sites():
    for name in ("index.html", "app.css", "app.js"):
        text = (Path(UI_DIR) / name).read_text(encoding="utf-8")
        assert not re.search(r"""(src|href)=["']https?://""", text), name
        assert "@import" not in text, name
